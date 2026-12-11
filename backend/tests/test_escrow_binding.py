"""Regression tests for the escrow-verification fix (Phase 2).

Before this fix, `POST /api/blockchain/record-transaction` checked only that a
transaction hash had a real, successful receipt whose `to` was the escrow
contract. It never checked WHO escrowed, HOW MUCH, or WHICH order — so a buyer
could place an expensive order, escrow one wei to an unrelated address, and
present that hash. The order was marked CONFIRMED, stock was decremented, and a
successful transaction was written to the seller's on-chain trust record.

These tests drive the route with a stub chain client that returns whatever
on-chain state the scenario needs, so each check can be exercised
independently of a live node.
"""
from __future__ import annotations

import pytest
from conftest import auth  # noqa: E402

from app.blockchain.client import order_reference
from app.config import settings
from app.models.models import BlockchainRecord, Order, OrderStatus, Seller, Transaction, User

ESCROW = "0x" + "11" * 20
REGISTRY = "0x" + "22" * 20
BUYER_WALLET = "0x" + "aa" * 20
SELLER_WALLET = "0x" + "bb" * 20
# the account escrow pays when a seller has no wallet of their own
SETTLEMENT_WALLET = "0x" + "cd" * 20
ATTACKER_WALLET = "0x" + "cc" * 20
TX_HASH = "0x" + "ab" * 32


def _expected_wei(amount: float) -> int:
    return int((float(amount) / settings.demo_units_per_eth) * 10**18)


class StubChain:
    """Just enough ChainClient for the verification path."""

    available = True
    can_write = True
    network = "ganache"
    escrow_address = ESCROW
    trust_registry_address = REGISTRY
    error = None
    signer_error = None

    def __init__(self, escrow_order: dict | None, escrow_order_id: int | None = 1):
        self._escrow_order = escrow_order
        self._escrow_order_id = escrow_order_id
        self.registry_writes: list[str] = []

    # -- reads
    def verify_transaction(self, tx_hash: str) -> dict:
        return {
            "tx_hash": tx_hash,
            "status": "CONFIRMED",
            "block_number": 42,
            "gas_used": 90_000,
            "contract_address": ESCROW,
            "targets_known_contract": True,
            "network": self.network,
            "chain_id": 1337,
            "block_timestamp": 1_700_000_000,
        }

    def decode_escrow_order_id(self, tx_hash: str) -> int | None:
        return self._escrow_order_id

    def get_escrow_order(self, escrow_order_id: int) -> dict | None:
        return self._escrow_order

    def latest_block(self) -> int:
        return 42

    def escrow_selectors(self) -> dict:
        return {}

    @staticmethod
    def seller_identity_address(seller):
        from app.blockchain.client import ChainClient

        return ChainClient.seller_identity_address(seller)

    @property
    def platform_settlement_address(self):
        return SETTLEMENT_WALLET

    # -- writes (record that they were attempted, so a rejected payment can be
    #    shown to have written nothing on chain)
    def record_transaction(self, *args, **kwargs):
        self.registry_writes.append("recordTransaction")
        return None

    def persist_record(self, *args, **kwargs):
        return None


def _funded_escrow(order_id: int, amount: float, **overrides) -> dict:
    escrow = {
        "buyer": BUYER_WALLET,
        "seller": SELLER_WALLET,
        "amount_wei": _expected_wei(amount),
        "status": 1,  # Funded
        "created_at": 1_700_000_000,
        "resolved_at": 0,
        "order_ref": "0x" + order_reference(order_id).hex().removeprefix("0x"),
    }
    escrow.update(overrides)
    return escrow


def _purge(db, order_id: int) -> None:
    """Remove the order and everything the route may have written for it.

    Leaving a Transaction row behind would collide with a later test through
    the unique constraint on transactions.order_id when SQLite reuses the id.
    """
    db.query(Transaction).filter(Transaction.order_id == order_id).delete()
    db.query(BlockchainRecord).filter(BlockchainRecord.order_id == order_id).delete()
    db.query(Order).filter(Order.id == order_id).delete()
    db.commit()


@pytest.fixture
def paid_order(db, seeded):
    """An order awaiting payment, with both wallets linked."""
    buyer = db.get(User, seeded["buyer_id"])
    seller = db.get(Seller, seeded["seller_id"])
    buyer.wallet_address = BUYER_WALLET
    seller.user.wallet_address = SELLER_WALLET

    order = Order(
        buyer_id=buyer.id,
        seller_id=seller.id,
        product_id=seeded["product_ids"][0],
        quantity=1,
        amount=2499.0,
        status=OrderStatus.AWAITING_PAYMENT,
    )
    db.add(order)
    db.commit()
    db.refresh(order)
    yield order
    _purge(db, order.id)


def _post(client, token, order_id, monkeypatch, chain):
    monkeypatch.setattr("app.routes.blockchain.get_chain_client", lambda: chain)
    return client.post(
        "/api/blockchain/record-transaction",
        json={"order_id": order_id, "tx_hash": TX_HASH},
        headers=auth(token),
    )


def test_matching_escrow_is_accepted(client, db, buyer_token, paid_order, monkeypatch):
    chain = StubChain(_funded_escrow(paid_order.id, paid_order.amount))
    response = _post(client, buyer_token, paid_order.id, monkeypatch, chain)

    assert response.status_code == 200, response.text
    db.refresh(paid_order)
    assert paid_order.status == OrderStatus.CONFIRMED
    assert paid_order.blockchain_tx_hash == TX_HASH


def test_underpaid_escrow_is_rejected(client, db, buyer_token, paid_order, monkeypatch):
    """The original attack: escrow one wei, claim a large order."""
    chain = StubChain(_funded_escrow(paid_order.id, paid_order.amount, amount_wei=1))
    response = _post(client, buyer_token, paid_order.id, monkeypatch, chain)

    assert response.status_code == 400
    assert "less than this order's value" in response.json()["detail"]
    db.refresh(paid_order)
    assert paid_order.status == OrderStatus.AWAITING_PAYMENT
    assert paid_order.blockchain_tx_hash is None
    assert chain.registry_writes == [], "nothing may be written on chain for a rejected payment"


def test_escrow_for_another_order_is_rejected(client, db, buyer_token, paid_order, monkeypatch):
    """A real, fully funded escrow — but committed to a different order id."""
    chain = StubChain(_funded_escrow(paid_order.id + 5000, paid_order.amount))
    response = _post(client, buyer_token, paid_order.id, monkeypatch, chain)

    assert response.status_code == 400
    assert "different order" in response.json()["detail"]
    db.refresh(paid_order)
    assert paid_order.status == OrderStatus.AWAITING_PAYMENT


def test_escrow_funded_by_another_wallet_is_rejected(
    client, db, buyer_token, paid_order, monkeypatch
):
    chain = StubChain(_funded_escrow(paid_order.id, paid_order.amount, buyer=ATTACKER_WALLET))
    response = _post(client, buyer_token, paid_order.id, monkeypatch, chain)

    assert response.status_code == 400
    assert "different wallet" in response.json()["detail"]


def test_escrow_naming_another_seller_is_rejected(
    client, db, buyer_token, paid_order, monkeypatch
):
    chain = StubChain(_funded_escrow(paid_order.id, paid_order.amount, seller=ATTACKER_WALLET))
    response = _post(client, buyer_token, paid_order.id, monkeypatch, chain)

    assert response.status_code == 400
    assert "different seller" in response.json()["detail"]


def test_already_released_escrow_is_rejected(client, db, buyer_token, paid_order, monkeypatch):
    chain = StubChain(_funded_escrow(paid_order.id, paid_order.amount, status=2))  # Completed
    response = _post(client, buyer_token, paid_order.id, monkeypatch, chain)

    assert response.status_code == 400
    assert "no longer in the funded state" in response.json()["detail"]


def test_transaction_that_created_no_escrow_is_rejected(
    client, db, buyer_token, paid_order, monkeypatch
):
    """A successful transaction to the escrow contract that is not a createOrder."""
    chain = StubChain(None, escrow_order_id=None)
    response = _post(client, buyer_token, paid_order.id, monkeypatch, chain)

    assert response.status_code == 400
    assert "did not create an escrow order" in response.json()["detail"]


def test_a_hash_cannot_confirm_two_orders(client, db, buyer_token, paid_order, monkeypatch):
    """Reuse was the multiplier on the original attack."""
    chain = StubChain(_funded_escrow(paid_order.id, paid_order.amount))
    assert _post(client, buyer_token, paid_order.id, monkeypatch, chain).status_code == 200

    second = Order(
        buyer_id=paid_order.buyer_id,
        seller_id=paid_order.seller_id,
        product_id=paid_order.product_id,
        quantity=1,
        amount=paid_order.amount,
        status=OrderStatus.AWAITING_PAYMENT,
    )
    db.add(second)
    db.commit()
    db.refresh(second)

    try:
        chain_two = StubChain(_funded_escrow(second.id, second.amount))
        response = _post(client, buyer_token, second.id, monkeypatch, chain_two)
        assert response.status_code == 409
        assert "already been recorded" in response.json()["detail"]
    finally:
        _purge(db, second.id)
