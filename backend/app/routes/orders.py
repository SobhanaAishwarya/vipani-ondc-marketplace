"""Order placement pipeline: validate -> fraud gate -> escrow handoff."""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy.orm import Session

from app.auth.deps import get_current_user
from app.config import settings
from app.database.session import get_db
from app.models.models import (
    InteractionType,
    Order,
    OrderStatus,
    Product,
    Seller,
    Transaction,
    TransactionStatus,
    User,
    UserRole,
)
from app.schemas.schemas import (
    FraudAssessment,
    OrderCreate,
    OrderCreateResponse,
    OrderOut,
)
from app.services import fraud_service, recommendation_service
from app.services.trust_service import recalculate_seller_trust

router = APIRouter(prefix="/api/orders", tags=["orders"])

# Demo conversion rate used to express an order amount as testnet ether.
# Testnet ETH has no monetary value; this only keeps demo amounts small enough
# to pay from a faucet-funded account. The rate is network-aware and
# env-overridable (see Settings.demo_units_per_eth): Sepolia ether comes from a
# rate-limited faucet, so the scale there is deliberately much larger.


def _to_out(db: Session, order: Order) -> OrderOut:
    data = OrderOut.model_validate(order)
    product = db.get(Product, order.product_id)
    seller = db.get(Seller, order.seller_id)
    buyer = db.get(User, order.buyer_id)
    data.product_name = product.name if product else None
    data.seller_name = seller.business_name if seller else None
    data.buyer_name = buyer.name if buyer else None
    data.seller_trust_score = seller.trust_score if seller else None
    return data



def build_escrow_intent(db: Session, order: Order, seller: Seller) -> dict:
    """Everything the browser needs to fund the escrow for one order.

    Built server-side and handed over ready to sign: the browser never encodes
    a contract call itself, so a tampered page cannot quietly redirect the
    payment. It is also used to resume payment for an order that was placed but
    left unpaid, which is why it lives here rather than inline.
    """
    from app.blockchain.client import get_chain_client, order_reference

    client = get_chain_client()
    units_per_eth = settings.demo_units_per_eth
    seller_wallet = seller.user.wallet_address if seller.user else None
    amount = float(order.amount)

    # Who the escrow contract will pay on release.
    #
    # createOrder(address seller, bytes32 orderRef) has to name a payee at the
    # moment the money goes in, and most sellers in this catalogue are imported
    # dataset participants with no Ethereum address of their own. Refusing
    # payment for their listings would make the escrow undemonstrable across
    # 99% of the catalogue, so instead it settles to a platform-operated
    # account that holds the funds on the seller's behalf - which is what a
    # real marketplace does for a seller who has not onboarded a payout method.
    #
    # The distinction is carried in `settlement_mode` and shown in the
    # interface. Nothing anywhere claims the platform address belongs to the
    # seller, and no wallet address is ever invented for a real participant.
    settlement_wallet = seller_wallet or client.platform_settlement_address
    settlement_mode = "seller" if seller_wallet else "platform"
    ready = bool(client.available and settlement_wallet)

    return {
        "order_id": order.id,
        "escrow_address": client.escrow_address,
        "seller_wallet": seller_wallet,
        "settlement_wallet": settlement_wallet,
        "settlement_mode": settlement_mode,
        "settlement_note": (
            None if settlement_mode == "seller" else
            "This seller has not linked a wallet, so the escrow settles to the "
            "platform's settlement account and the funds are held on their behalf."
        ),
        "order_reference": "0x" + order_reference(order.id).hex().removeprefix("0x"),
        "calldata": (
            client.encode_create_order(settlement_wallet, order.id)
            if settlement_wallet else None
        ),
        "selectors": client.escrow_selectors(),
        # The demo rate converts catalogue units to test ether at a fixed,
        # arbitrary ratio so a local chain can carry the payment. It is not an
        # exchange rate, and the order's own currency travels with it so the
        # interface never implies one.
        "currency": order.currency,
        "amount_wei": str(int((amount / units_per_eth) * 10**18)),
        "amount_eth": round(amount / units_per_eth, 8),
        "chain_id": settings.chain_id,
        "network": settings.BLOCKCHAIN_NETWORK,
        "demo_units_per_eth": units_per_eth,
        "ready": ready,
        "reason": None if ready else (
            "No settlement account is configured for this deployment, so payment "
            "cannot be taken. Set PLATFORM_SETTLEMENT_ADDRESS."
            if client.available
            else (client.error or "The settlement network is unavailable right now")
        ),
    }


@router.post("", response_model=OrderCreateResponse, status_code=status.HTTP_201_CREATED)
def create_order(
    payload: OrderCreate,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> OrderCreateResponse:
    if user.role != UserRole.BUYER:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Only buyers can place orders")

    product = db.get(Product, payload.product_id)
    if product is None or not product.is_active:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Product not found")
    if product.stock < payload.quantity:
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            f"Only {product.stock} unit(s) left in stock",
        )

    seller = db.get(Seller, product.seller_id)
    if seller is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Seller not found")
    if seller.user_id == user.id:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "You cannot buy your own product")

    amount = round(float(product.price) * payload.quantity, 2)

    order = Order(
        buyer_id=user.id,
        seller_id=seller.id,
        product_id=product.id,
        quantity=payload.quantity,
        amount=amount,
        currency=product.currency,
        status=OrderStatus.CREATED,
        shipping_name=payload.shipping_name,
        shipping_address=payload.shipping_address,
        shipping_city=payload.shipping_city,
        shipping_postcode=payload.shipping_postcode,
    )
    db.add(order)
    db.flush()

    # ---- AI fraud gate ----------------------------------------------------
    assessment, approved = fraud_service.screen_order(
        db, order=order, buyer=user, seller=seller, product=product,
        shipping_city=payload.shipping_city,
    )

    transaction = Transaction(
        order_id=order.id,
        buyer_id=user.id,
        seller_id=seller.id,
        amount=amount,
        transaction_status=TransactionStatus.PENDING,
        fraud_score=assessment["risk_probability"],
        network=settings.BLOCKCHAIN_NETWORK,
    )
    db.add(transaction)
    db.commit()
    db.refresh(order)

    recommendation_service.log_interaction(db, user.id, product.id, InteractionType.CART)

    escrow = build_escrow_intent(db, order, seller) if approved else None

    message = (
        "Order approved. Confirm the payment in MetaMask to record it on the blockchain."
        if approved
        else (
            "Order blocked by the fraud detection model and referred to an "
            "administrator. No payment has been taken."
        )
    )

    return OrderCreateResponse(
        order=_to_out(db, order),
        fraud=FraudAssessment(**assessment),
        approved=approved,
        message=message,
        escrow=escrow,
    )


@router.get("", response_model=list[OrderOut])
def list_orders(
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
    status_filter: OrderStatus | None = Query(default=None, alias="status"),
    limit: int = Query(default=100, ge=1, le=500),
) -> list[OrderOut]:
    query = db.query(Order)
    if user.role == UserRole.BUYER:
        query = query.filter(Order.buyer_id == user.id)
    elif user.role == UserRole.SELLER:
        seller = db.query(Seller).filter(Seller.user_id == user.id).first()
        if seller is None:
            return []
        query = query.filter(Order.seller_id == seller.id)
    # ADMIN sees everything

    if status_filter:
        query = query.filter(Order.status == status_filter)

    rows = query.order_by(Order.created_at.desc()).limit(limit).all()
    return [_to_out(db, o) for o in rows]


@router.get("/{order_id}", response_model=OrderOut)
def get_order(
    order_id: int,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> OrderOut:
    order = db.get(Order, order_id)
    if order is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Order not found")
    _assert_can_see(db, user, order)
    return _to_out(db, order)


@router.get("/{order_id}/escrow-intent")
def escrow_intent(
    order_id: int,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    """Re-issue the payment instruction for an order that was placed but not paid.

    Only the buyer on the order can ask for it, and only while the order is
    still waiting to be paid: once an order is funded, handing out a fresh
    payment instruction would invite a second payment for the same thing.
    """
    order = db.get(Order, order_id)
    if order is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Order not found")
    if order.buyer_id != user.id:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "This is not your order")
    if order.status != OrderStatus.AWAITING_PAYMENT:
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            f"This order is {order.status.value.replace('_', ' ').lower()}, so it is not awaiting payment",
        )
    seller = db.get(Seller, order.seller_id)
    if seller is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Seller not found")
    return build_escrow_intent(db, order, seller)


@router.post("/{order_id}/status", response_model=OrderOut)
def update_status(
    order_id: int,
    new_status: OrderStatus = Query(...),
    tx_hash: str | None = Query(
        default=None,
        description="Hash of the buyer's MetaMask confirmDelivery() transaction, "
        "when completing an escrow-paid order. Verified against the node.",
    ),
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> OrderOut:
    """Advance an order through its lifecycle.

    Who may set what is enforced here: a seller ships, a buyer confirms
    delivery/completion, an admin may correct anything.
    """
    order = db.get(Order, order_id)
    if order is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Order not found")

    seller = db.get(Seller, order.seller_id)
    is_seller = seller is not None and seller.user_id == user.id
    is_buyer = order.buyer_id == user.id
    is_admin = user.role == UserRole.ADMIN

    seller_allowed = {OrderStatus.SHIPPED, OrderStatus.CANCELLED}
    buyer_allowed = {OrderStatus.DELIVERED, OrderStatus.COMPLETED, OrderStatus.CANCELLED}

    if is_admin:
        pass
    elif is_seller and new_status in seller_allowed:
        pass
    elif is_buyer and new_status in buyer_allowed:
        pass
    else:
        raise HTTPException(
            status.HTTP_403_FORBIDDEN, f"You are not permitted to set status {new_status.value}"
        )

    if order.status == OrderStatus.DISPUTED and not is_admin:
        raise HTTPException(
            status.HTTP_409_CONFLICT, "This order is under dispute and cannot be changed"
        )

    order.status = new_status
    if new_status == OrderStatus.COMPLETED and order.transaction:
        order.transaction.transaction_status = TransactionStatus.CONFIRMED

    # The buyer released the escrow in MetaMask. As with payments, the hash is
    # only recorded after the backend has fetched a real, successful receipt
    # for it that targets our escrow contract - the browser's word is not enough.
    if new_status == OrderStatus.COMPLETED and tx_hash:
        from app.blockchain.client import get_chain_client
        from app.models.models import ChainEventType

        client = get_chain_client()
        verified = client.verify_transaction(tx_hash)
        if (
            verified is None
            or verified["status"] != "CONFIRMED"
            or (verified.get("contract_address") or "").lower()
            != (client.escrow_address or "").lower()
        ):
            raise HTTPException(
                status.HTTP_422_UNPROCESSABLE_ENTITY,
                "The escrow release transaction could not be verified on chain",
            )

        # A successful escrow transaction is not enough: it must be THIS
        # order's confirmDelivery. Otherwise any escrow transaction at all -
        # including the buyer's own unrelated one - would mark an order
        # complete and release nothing.
        call = client.decode_escrow_call(tx_hash)
        if (
            call is None
            or call.get("function") != "confirmDelivery"
            or call.get("order_id") != order.escrow_order_id
        ):
            raise HTTPException(
                status.HTTP_422_UNPROCESSABLE_ENTITY,
                "That transaction is not the delivery confirmation for this order",
            )
        client.persist_record(
            db,
            event_type=ChainEventType.ESCROW_RELEASED,
            result=verified,
            order_id=order.id,
            seller_id=order.seller_id,
        )
    if new_status == OrderStatus.CANCELLED and order.transaction:
        order.transaction.transaction_status = TransactionStatus.REFUNDED
    db.commit()

    # Completing or cancelling an order changes the seller's history, so the
    # trust score is recomputed and re-published on chain.
    if new_status in (
        OrderStatus.COMPLETED, OrderStatus.DELIVERED,
        OrderStatus.CANCELLED, OrderStatus.REFUNDED,
    ):
        recalculate_seller_trust(db, order.seller_id)

    db.refresh(order)
    return _to_out(db, order)


def _assert_can_see(db: Session, user: User, order: Order) -> None:
    if user.role == UserRole.ADMIN:
        return
    if order.buyer_id == user.id:
        return
    seller = db.get(Seller, order.seller_id)
    if seller and seller.user_id == user.id:
        return
    raise HTTPException(status.HTTP_403_FORBIDDEN, "You do not have access to this order")
