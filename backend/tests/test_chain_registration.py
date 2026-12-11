"""Regression: trust data must reach the chain for sellers who were never
registered in the TrustRegistry (every seeded seller, and everyone after a
fresh contract deployment). Before the fix, update_trust_score silently
returned None for an unregistered seller and nothing was ever published."""
from __future__ import annotations

import uuid

from app.models.models import BlockchainRecord, ChainEventType, Seller
from app.services import trust_service


class _Fn:
    def __init__(self, value):
        self._value = value

    def call(self):
        return self._value


class FakeChain:
    """Just enough of ChainClient to exercise the registration path."""

    available = True
    can_write = True
    network = "ganache"

    def __init__(self):
        self.registered: set[str] = set()
        self.writes: list[str] = []
        self._salt = uuid.uuid4().hex[:16]
        chain = self

        class _Functions:
            @staticmethod
            def isRegistered(addr):  # noqa: N802
                return _Fn(addr.lower() in chain.registered)

        self.trust_registry = type("R", (), {"functions": _Functions})()

    # A seller is identified on chain by their wallet when they have one and by
    # a derived address when they do not. The double delegates to the real
    # implementation rather than reimplementing it, so this test keeps failing
    # if that rule ever changes.
    @staticmethod
    def seller_identity_address(seller):
        from app.blockchain.client import ChainClient

        return ChainClient.seller_identity_address(seller)

    @property
    def platform_settlement_address(self):
        return "0x" + "cd" * 20

    def _result(self, label):
        self.writes.append(label)
        return {"tx_hash": "0x" + self._salt + f"{len(self.writes):048x}", "block_number": len(self.writes),
                "contract_address": "0x" + "ab" * 20, "network": "ganache", "gas_used": 50_000}

    def register_seller(self, wallet, profile_hash, score):
        if wallet.lower() in self.registered:
            return None
        self.registered.add(wallet.lower())
        return self._result("registerSeller")

    def update_trust_score(self, wallet, score):
        if wallet.lower() not in self.registered:
            return None  # what the real client does for an unregistered seller
        return self._result("updateTrustScore")

    def persist_record(self, db, *, event_type, result, order_id=None, seller_id=None):
        db.add(BlockchainRecord(event_type=event_type, seller_id=seller_id, order_id=order_id,
                                tx_hash=result["tx_hash"], block_number=result["block_number"],
                                network="ganache", status="CONFIRMED"))
        db.flush()


def test_unregistered_seller_is_registered_before_trust_update(db, seeded, monkeypatch):
    chain = FakeChain()
    monkeypatch.setattr("app.blockchain.client.get_chain_client", lambda: chain)

    seller = db.get(Seller, seeded["seller_id"])
    seller.onchain_registered = False
    db.commit()

    trust_service.recalculate_seller_trust(db, seller.id)

    assert chain.writes == ["registerSeller", "updateTrustScore"]
    assert seller.onchain_registered is True
    kinds = {r.event_type for r in db.query(BlockchainRecord).filter_by(seller_id=seller.id)}
    assert ChainEventType.SELLER_REGISTERED in kinds
    assert ChainEventType.TRUST_SCORE_UPDATED in kinds


def test_registration_is_not_repeated(db, seeded, monkeypatch):
    chain = FakeChain()
    monkeypatch.setattr("app.blockchain.client.get_chain_client", lambda: chain)
    seller = db.get(Seller, seeded["seller_id"])

    trust_service.recalculate_seller_trust(db, seller.id)
    trust_service.recalculate_seller_trust(db, seller.id)

    assert chain.writes.count("registerSeller") == 1
    assert chain.writes.count("updateTrustScore") == 2
