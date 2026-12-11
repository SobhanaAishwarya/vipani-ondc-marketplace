"""Blockchain verification endpoints.

Critical rule enforced here: a transaction hash is only ever accepted after the
backend has independently fetched a REAL receipt for it from the Ethereum node
and confirmed it succeeded and touched one of our deployed contracts. There is
no code path in this file that invents a hash.
"""
from __future__ import annotations

import time

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy.orm import Session

from app.auth.deps import get_current_user
from app.blockchain.client import get_chain_client, reset_chain_client
from app.config import settings
from app.database.session import get_db
from app.models.models import (
    BlockchainRecord,
    ChainEventType,
    Order,
    OrderStatus,
    Seller,
    Transaction,
    TransactionStatus,
    User,
    UserRole,
)
from app.schemas.schemas import (
    BlockchainStatus,
    BlockchainTransactionOut,
    RecordTransactionRequest,
)
from app.services.trust_service import recalculate_seller_trust

# MarketplaceEscrow.Status.Funded - the only state a fresh payment may be in.
ESCROW_STATUS_FUNDED = 1

router = APIRouter(prefix="/api/blockchain", tags=["blockchain"])


@router.get("/status", response_model=BlockchainStatus)
def chain_status() -> BlockchainStatus:
    client = get_chain_client()
    connected = client.available
    return BlockchainStatus(
        connected=connected,
        network=client.network,
        chain_id=settings.chain_id if connected else None,
        rpc_url_configured=bool(settings.rpc_url),
        latest_block=client.latest_block(),
        trust_registry_address=client.trust_registry_address,
        escrow_address=client.escrow_address,
        explorer_trust_registry=settings.explorer_address_url(client.trust_registry_address)
        if client.trust_registry_address
        else None,
        explorer_escrow=settings.explorer_address_url(client.escrow_address)
        if client.escrow_address
        else None,
        backend_signer=client.signer_address,
        can_write=client.can_write,
        signer_error=client.signer_error,
        selectors=client.escrow_selectors(),
        message=client.status_message,
    )


@router.post("/reconnect", response_model=BlockchainStatus)
def reconnect(user: User = Depends(get_current_user)) -> BlockchainStatus:
    """Rebuild the web3 client, e.g. after a fresh `truffle migrate`."""
    if user.role != UserRole.ADMIN:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Admins only")
    reset_chain_client()
    return chain_status()


@router.post("/record-transaction", response_model=BlockchainTransactionOut)
def record_transaction(
    payload: RecordTransactionRequest,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> BlockchainTransactionOut:
    """Verify a MetaMask-signed escrow payment and confirm the order.

    Flow: the buyer signed `MarketplaceEscrow.createOrder` in MetaMask and the
    frontend now reports the resulting hash. The backend re-fetches the receipt
    from the node, checks it succeeded, checks it actually hit our escrow
    contract, and only then marks the order confirmed.
    """
    order = db.get(Order, payload.order_id)
    if order is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Order not found")
    if order.buyer_id != user.id and user.role != UserRole.ADMIN:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "This is not your order")
    if order.status == OrderStatus.FRAUD_FLAGGED:
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            "This order was blocked by fraud detection and cannot be paid",
        )
    if order.blockchain_tx_hash:
        raise HTTPException(
            status.HTTP_409_CONFLICT, "This order already has a recorded transaction"
        )

    client = get_chain_client()
    if not client.available:
        # The client error text can contain the RPC URL, which carries an API
        # key on a hosted endpoint. The detail stays in the server log.
        raise HTTPException(
            status.HTTP_503_SERVICE_UNAVAILABLE,
            "Blockchain node unavailable. See the server log for details.",
        )

    # Wait briefly for the node to surface the receipt. This is the measured
    # confirmation time reported for KPI 4.
    started = time.perf_counter()
    verified = None
    deadline = started + 120
    while time.perf_counter() < deadline:
        verified = client.verify_transaction(payload.tx_hash)
        if verified:
            break
        time.sleep(1.0)
    elapsed = time.perf_counter() - started

    if verified is None:
        raise HTTPException(
            status.HTTP_404_NOT_FOUND,
            "No receipt found for that transaction hash on the configured network",
        )
    if verified["status"] != "CONFIRMED":
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "That transaction failed on chain")
    if not verified["targets_known_contract"]:
        raise HTTPException(
            status.HTTP_400_BAD_REQUEST,
            "That transaction did not interact with this marketplace's contracts",
        )

    # ------------------------------------------------------------------
    # Bind the transaction to THIS order.
    #
    # A receipt that merely touched the escrow contract proves nothing: a buyer
    # could escrow one wei to an unrelated address and present that hash for a
    # large order. So the escrow order is read back from the contract and every
    # field is checked against what this marketplace actually asked for.
    # ------------------------------------------------------------------
    if _hash_already_used(db, verified["tx_hash"], order.id):
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            "That transaction has already been recorded against another order",
        )

    # The escrow id is taken from the contract's own event, never from the
    # request body, which is attacker-controlled.
    escrow_order_id = client.decode_escrow_order_id(payload.tx_hash)
    if escrow_order_id is None:
        raise HTTPException(
            status.HTTP_400_BAD_REQUEST,
            "That transaction did not create an escrow order on this marketplace's contract",
        )

    _assert_escrow_matches_order(db, client, order, escrow_order_id)

    order.blockchain_tx_hash = verified["tx_hash"]
    order.escrow_order_id = escrow_order_id
    order.status = OrderStatus.CONFIRMED

    product = order.product
    if product and product.stock >= order.quantity:
        product.stock -= order.quantity

    transaction = order.transaction or Transaction(
        order_id=order.id,
        buyer_id=order.buyer_id,
        seller_id=order.seller_id,
        amount=order.amount,
    )
    transaction.transaction_status = TransactionStatus.CONFIRMED
    transaction.blockchain_hash = verified["tx_hash"]
    transaction.block_number = verified["block_number"]
    transaction.network = verified["network"]
    transaction.contract_address = verified["contract_address"]
    transaction.gas_used = verified["gas_used"]
    transaction.processing_seconds = round(elapsed, 4)
    db.add(transaction)

    client.persist_record(
        db,
        event_type=ChainEventType.ESCROW_CREATED,
        result={
            "tx_hash": verified["tx_hash"],
            "block_number": verified["block_number"],
            "contract_address": verified["contract_address"],
            "network": verified["network"],
            "gas_used": verified["gas_used"],
            "processing_seconds": round(elapsed, 4),
        },
        order_id=order.id,
        seller_id=order.seller_id,
    )
    db.commit()

    # Anchor the transaction in the trust registry and refresh the seller score.
    _record_in_registry(db, order)
    recalculate_seller_trust(db, order.seller_id)

    return BlockchainTransactionOut(
        order_id=order.id,
        tx_hash=verified["tx_hash"],
        status=verified["status"],
        block_number=verified["block_number"],
        contract_address=verified["contract_address"],
        network=verified["network"],
        chain_id=verified["chain_id"],
        gas_used=verified["gas_used"],
        processing_seconds=round(elapsed, 4),
        timestamp=transaction.created_at,
        explorer_url=settings.explorer_tx_url(verified["tx_hash"]),
    )


def _hash_already_used(db: Session, tx_hash: str, order_id: int) -> bool:
    return (
        db.query(Order)
        .filter(Order.blockchain_tx_hash == tx_hash, Order.id != order_id)
        .first()
        is not None
    )


def _assert_escrow_matches_order(db: Session, client, order: Order, escrow_order_id: int) -> None:
    """Every check that ties an on-chain escrow to one marketplace order.

    Raises 400 on the first mismatch. Kept in one place so the rules are
    auditable and testable rather than scattered through the route.
    """
    from app.blockchain.client import order_reference

    escrow = client.get_escrow_order(escrow_order_id)
    if escrow is None:
        raise HTTPException(
            status.HTTP_400_BAD_REQUEST, "The escrow order could not be read from the contract"
        )

    # 1. The escrow must carry the commitment for THIS order id.
    expected_ref = "0x" + order_reference(order.id).hex().removeprefix("0x")
    if (escrow.get("order_ref") or "").lower() != expected_ref.lower():
        raise HTTPException(
            status.HTTP_400_BAD_REQUEST,
            "That escrow transaction references a different order",
        )

    # 2. The buyer on chain must be the account making the claim.
    buyer = db.get(User, order.buyer_id)
    buyer_wallet = (buyer.wallet_address or "") if buyer else ""
    if not buyer_wallet or escrow["buyer"].lower() != buyer_wallet.lower():
        raise HTTPException(
            status.HTTP_400_BAD_REQUEST,
            "The escrow was funded by a different wallet than the one linked to this account",
        )

    # 3. The payee on chain must be the one this order is entitled to pay.
    #
    #    A seller with a linked wallet must match it exactly. A seller without
    #    one settles to the platform settlement account, and ONLY that account -
    #    so this stays a real check rather than a hole. An escrow naming any
    #    other address is refused either way.
    seller = db.get(Seller, order.seller_id)
    seller_wallet = (seller.user.wallet_address or "") if seller and seller.user else ""
    onchain_payee = (escrow["seller"] or "").lower()
    if seller_wallet:
        if onchain_payee != seller_wallet.lower():
            raise HTTPException(
                status.HTTP_400_BAD_REQUEST, "The escrow names a different seller than this order"
            )
    else:
        settlement = (client.platform_settlement_address or "").lower()
        if not settlement or onchain_payee != settlement:
            raise HTTPException(
                status.HTTP_400_BAD_REQUEST,
                "This seller has no wallet, so the escrow must name the platform "
                "settlement account - it names a different address",
            )

    # 4. The amount held must cover the order. Overpayment is allowed;
    #    underpayment is exactly the attack this check exists for.
    expected_wei = int((float(order.amount) / settings.demo_units_per_eth) * 10**18)
    if escrow["amount_wei"] < expected_wei:
        raise HTTPException(
            status.HTTP_400_BAD_REQUEST,
            f"The escrow holds less than this order's value "
            f"({escrow['amount_wei']} wei escrowed, {expected_wei} wei required)",
        )

    # 5. The funds must still be held, not already released or refunded.
    if escrow["status"] != ESCROW_STATUS_FUNDED:
        raise HTTPException(
            status.HTTP_400_BAD_REQUEST,
            "That escrow order is no longer in the funded state",
        )


def _record_in_registry(db: Session, order: Order) -> None:
    client = get_chain_client()
    seller = db.get(Seller, order.seller_id)
    buyer = db.get(User, order.buyer_id)
    if not client.available or not seller or not seller.user:
        return
    # The seller is identified on chain by their own wallet when they have
    # one, and otherwise by a derived identity address - so an imported
    # seller's record still reaches the registry. The buyer must have a real
    # wallet, which they necessarily do: they just signed the payment.
    seller_identity = client.seller_identity_address(seller)
    buyer_wallet = buyer.wallet_address if buyer else None
    if not seller_identity or not buyer_wallet:
        return
    from app.services.trust_service import ensure_seller_onchain

    if not ensure_seller_onchain(db, seller):
        return
    try:
        result = client.record_transaction(
            seller_identity, buyer_wallet, order.id, int(order.amount * 100), True
        )
    except Exception:  # pragma: no cover
        return
    if result:
        client.persist_record(
            db,
            event_type=ChainEventType.TRANSACTION_RECORDED,
            result=result,
            order_id=order.id,
            seller_id=seller.id,
        )
        db.commit()


@router.get("/transaction/{order_id}", response_model=BlockchainTransactionOut)
def get_transaction(
    order_id: int,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> BlockchainTransactionOut:
    order = db.get(Order, order_id)
    if order is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Order not found")
    if user.role != UserRole.ADMIN and order.buyer_id != user.id:
        seller = db.get(Seller, order.seller_id)
        if not (seller and seller.user_id == user.id):
            raise HTTPException(status.HTTP_403_FORBIDDEN, "No access to this order")
    if not order.blockchain_tx_hash:
        raise HTTPException(
            status.HTTP_404_NOT_FOUND, "This order has no blockchain transaction yet"
        )

    transaction = order.transaction
    # Re-verify live against the chain rather than trusting the stored row.
    live = get_chain_client().verify_transaction(order.blockchain_tx_hash)

    return BlockchainTransactionOut(
        order_id=order.id,
        tx_hash=order.blockchain_tx_hash,
        status=live["status"] if live else (transaction.transaction_status.value if transaction else "UNKNOWN"),
        block_number=(live or {}).get("block_number") or (transaction.block_number if transaction else None),
        contract_address=(live or {}).get("contract_address")
        or (transaction.contract_address if transaction else None),
        network=(live or {}).get("network") or settings.BLOCKCHAIN_NETWORK,
        chain_id=settings.chain_id,
        gas_used=(live or {}).get("gas_used") or (transaction.gas_used if transaction else None),
        processing_seconds=transaction.processing_seconds if transaction else None,
        timestamp=transaction.created_at if transaction else None,
        explorer_url=settings.explorer_tx_url(order.blockchain_tx_hash),
    )


@router.get("/records", response_model=list[dict])
def list_records(
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
    limit: int = Query(default=100, ge=1, le=500),
) -> list[dict]:
    """Every on-chain write this marketplace has made. Admin audit view."""
    if user.role != UserRole.ADMIN:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Admins only")
    rows = (
        db.query(BlockchainRecord)
        .order_by(BlockchainRecord.created_at.desc())
        .limit(limit)
        .all()
    )
    return [
        {
            "id": r.id,
            "event_type": r.event_type.value,
            "order_id": r.order_id,
            "seller_id": r.seller_id,
            "tx_hash": r.tx_hash,
            "block_number": r.block_number,
            "contract_address": r.contract_address,
            "network": r.network,
            "gas_used": r.gas_used,
            "processing_seconds": r.processing_seconds,
            "status": r.status,
            "created_at": r.created_at.isoformat(),
            "explorer_url": settings.explorer_tx_url(r.tx_hash),
        }
        for r in rows
    ]
