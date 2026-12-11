"""Decentralized trust scoring.

THE FORMULA (documented in docs/trust-scoring.md and reproduced here so the
code and the documentation cannot drift apart).

A seller's trust score is the sum of five components, each with a fixed maximum,
clamped to the range 0..100:

    Trust Score = Transaction + Rating + Verification + Dispute + Fraud

  1. Transaction component  (max 35)
       success_rate      = successful / (successful + cancelled)      in 0..1
       volume_factor     = min(1, log10(1 + successful) / log10(51))  in 0..1
       component         = 35 * (0.70 * success_rate + 0.30 * volume_factor)
     Rationale: a seller with 100% success over 2 orders should not outrank a
     seller with 97% success over 400 orders, so both quality and volume count.

  2. Rating component       (max 25)
       component = 25 * (average_rating / 5)

  3. Verification component (max 15)
       VERIFIED 15 | PENDING 7 | UNVERIFIED 0

  4. Dispute component      (max 15, a penalty applied against the maximum)
       dispute_rate = disputes / max(1, total_transactions)
       loss_rate    = disputes_lost / max(1, disputes)
       component    = 15 * (1 - min(1, 2.0 * dispute_rate)) * (1 - 0.5 * loss_rate)

  5. Fraud-history component (max 10, a penalty applied against the maximum)
       component = 10 * (0.6 ** fraud_flags)
     Each confirmed fraud flag removes 40% of the remaining fraud credit, so the
     penalty is heavy for the first flag and asymptotically approaches zero.

  New sellers with no history start at NEUTRAL_START = 50.0 so that they are
  neither trusted nor blacklisted before any evidence exists (the cold-start
  problem). Once a seller has at least one completed transaction the formula
  above takes over completely.

The score is stored in the database AND mirrored to the TrustRegistry smart
contract, so the on-chain copy provides a tamper-evident audit trail that no
single marketplace operator can silently rewrite.
"""
from __future__ import annotations

import math
from dataclasses import asdict, dataclass

from sqlalchemy import func
from sqlalchemy.orm import Session

from app.models.models import (
    ChainEventType,
    Dispute,
    DisputeResolution,
    Order,
    OrderStatus,
    Seller,
    TrustScore,
    VerificationStatus,
)

NEUTRAL_START = 50.0

MAX_TRANSACTION = 35.0
MAX_RATING = 25.0
MAX_VERIFICATION = 15.0
MAX_DISPUTE = 15.0
MAX_FRAUD = 10.0

VERIFICATION_POINTS = {
    VerificationStatus.VERIFIED: MAX_VERIFICATION,
    VerificationStatus.PENDING: 7.0,
    VerificationStatus.UNVERIFIED: 0.0,
}


@dataclass
class TrustBreakdownData:
    transaction_component: float
    rating_component: float
    verification_component: float
    dispute_component: float
    fraud_component: float
    raw_total: float
    final_score: float

    def as_dict(self) -> dict:
        return asdict(self)


def compute_trust(
    *,
    successful: int,
    cancelled: int,
    disputes: int,
    disputes_lost: int,
    fraud_flags: int,
    average_rating: float,
    verification: VerificationStatus,
) -> TrustBreakdownData:
    """Pure function implementing the documented formula. Unit-testable."""
    total_tx = successful + cancelled

    # 1. transactions
    if total_tx == 0:
        transaction_component = 0.0
    else:
        success_rate = successful / total_tx
        volume_factor = min(1.0, math.log10(1 + successful) / math.log10(51))
        transaction_component = MAX_TRANSACTION * (0.70 * success_rate + 0.30 * volume_factor)

    # 2. rating
    rating_component = MAX_RATING * (max(0.0, min(5.0, average_rating)) / 5.0)

    # 3. verification
    verification_component = VERIFICATION_POINTS.get(verification, 0.0)

    # 4. disputes
    dispute_rate = disputes / max(1, total_tx)
    loss_rate = (disputes_lost / disputes) if disputes else 0.0
    dispute_component = MAX_DISPUTE * (1 - min(1.0, 2.0 * dispute_rate)) * (1 - 0.5 * loss_rate)

    # 5. fraud history
    fraud_component = MAX_FRAUD * (0.6**max(0, fraud_flags))

    raw_total = (
        transaction_component
        + rating_component
        + verification_component
        + dispute_component
        + fraud_component
    )

    if total_tx == 0 and disputes == 0 and fraud_flags == 0:
        # Cold start: no evidence yet, fall back to the neutral baseline but
        # still credit verification, which is evidence that does exist.
        final = NEUTRAL_START + (verification_component - MAX_VERIFICATION / 2) * 0.5
    else:
        final = raw_total

    final = max(0.0, min(100.0, final))
    return TrustBreakdownData(
        transaction_component=round(transaction_component, 2),
        rating_component=round(rating_component, 2),
        verification_component=round(verification_component, 2),
        dispute_component=round(dispute_component, 2),
        fraud_component=round(fraud_component, 2),
        raw_total=round(raw_total, 2),
        final_score=round(final, 2),
    )


def get_or_create_trust_row(db: Session, seller_id: int) -> TrustScore:
    row = db.query(TrustScore).filter(TrustScore.seller_id == seller_id).first()
    if row is None:
        row = TrustScore(seller_id=seller_id, score=NEUTRAL_START)
        db.add(row)
        db.flush()
    return row


def refresh_counters(db: Session, seller_id: int) -> TrustScore:
    """Recount a seller's history directly from orders/disputes (no drift)."""
    row = get_or_create_trust_row(db, seller_id)

    successful = (
        db.query(func.count(Order.id))
        .filter(
            Order.seller_id == seller_id,
            Order.status.in_([OrderStatus.COMPLETED, OrderStatus.DELIVERED]),
        )
        .scalar()
        or 0
    )
    cancelled = (
        db.query(func.count(Order.id))
        .filter(
            Order.seller_id == seller_id,
            Order.status.in_([OrderStatus.CANCELLED, OrderStatus.REFUNDED]),
        )
        .scalar()
        or 0
    )
    disputes = (
        db.query(func.count(Dispute.id)).filter(Dispute.seller_id == seller_id).scalar() or 0
    )
    disputes_lost = (
        db.query(func.count(Dispute.id))
        .filter(
            Dispute.seller_id == seller_id,
            Dispute.resolution.in_(
                [DisputeResolution.REFUND_BUYER, DisputeResolution.PARTIAL_REFUND]
            ),
        )
        .scalar()
        or 0
    )
    fraud_flags = (
        db.query(func.count(Order.id))
        .filter(Order.seller_id == seller_id, Order.status == OrderStatus.FRAUD_FLAGGED)
        .scalar()
        or 0
    )

    # Average rating across the seller's rated products.
    from app.models.models import Product

    avg_rating = (
        db.query(func.avg(Product.rating))
        .filter(Product.seller_id == seller_id, Product.rating_count > 0)
        .scalar()
    )

    # ------------------------------------------------------------------
    # Observed performance from a real dataset (Phase 3).
    #
    # For a seller imported from a public dataset, the counts above are only
    # this marketplace's own activity - usually nothing. The seller's REAL
    # delivery history lives in `seller_performance`, recorded by the ingestion
    # pipeline with its provenance, and is added here so the trust score is
    # computed from observed behaviour rather than from an empty history.
    #
    # Only what the source actually measures is used:
    #   delivered -> successful, cancelled -> cancelled, review mean -> rating.
    # The dataset has no dispute or fraud field, so those components stay at
    # this marketplace's own (live) counts. Late deliveries are recorded by the
    # pipeline and reported in the UI, but they are NOT folded into the score,
    # because the published formula has no term for them.
    # ------------------------------------------------------------------
    from app.models.models import SellerPerformance

    performance = (
        db.query(SellerPerformance).filter(SellerPerformance.seller_id == seller_id).first()
    )

    dataset_rating = None
    if performance is not None:
        successful = int(successful) + int(performance.delivered_orders)
        cancelled = int(cancelled) + int(performance.cancelled_orders)
        dataset_rating = performance.average_review_score

    row.successful_transactions = int(successful)
    row.cancelled_transactions = int(cancelled)
    row.disputes = int(disputes)
    row.disputes_lost = int(disputes_lost)
    row.fraud_flags = int(fraud_flags)
    # Prefer the dataset's real review mean; fall back to product ratings where
    # the catalogue actually carries them.
    row.average_rating = float(
        dataset_rating if dataset_rating is not None else (avg_rating or 0.0)
    )
    return row


def recalculate_seller_trust(
    db: Session, seller_id: int, *, push_onchain: bool = True
) -> tuple[float, TrustBreakdownData]:
    """Recompute, persist, and (optionally) mirror the score on chain."""
    seller = db.get(Seller, seller_id)
    if seller is None:
        raise ValueError(f"Seller {seller_id} not found")

    row = refresh_counters(db, seller_id)
    breakdown = compute_trust(
        successful=row.successful_transactions,
        cancelled=row.cancelled_transactions,
        disputes=row.disputes,
        disputes_lost=row.disputes_lost,
        fraud_flags=row.fraud_flags,
        average_rating=row.average_rating,
        verification=seller.verification_status,
    )

    row.score = breakdown.final_score
    seller.trust_score = breakdown.final_score
    db.flush()

    if push_onchain:
        _mirror_onchain(db, seller, breakdown.final_score)

    db.commit()
    return breakdown.final_score, breakdown


def ensure_seller_onchain(db: Session, seller: Seller) -> bool:
    """Make sure the seller exists in the TrustRegistry before any write.

    Every registry write (recordTransaction, updateTrustScore, recordDispute)
    reverts for an unregistered seller. Sellers are normally registered when
    they link a wallet, but a seller who already had a wallet when the
    contracts were (re)deployed - every seeded demo seller, or anyone after a
    fresh Ganache run - would otherwise be skipped silently, and no trust data
    would ever reach the chain. So the first chain write for a seller
    registers them. The check reads the CHAIN, not the database flag, because
    a redeployed contract starts empty.
    """
    from web3 import Web3

    from app.blockchain.client import get_chain_client

    client = get_chain_client()
    # Identify by wallet when the seller has one, otherwise by their derived
    # identity address, so an imported seller still gets an on-chain record.
    addr = client.seller_identity_address(seller)
    if not client.available or not client.can_write or not addr:
        return False
    addr = Web3.to_checksum_address(addr)
    try:
        if client.trust_registry.functions.isRegistered(addr).call():
            if not seller.onchain_registered:
                seller.onchain_registered = True
                db.commit()
            return True
    except Exception:  # pragma: no cover - network dependent
        return False

    profile_hash = Web3.keccak(
        text=f"seller:{seller.id}:{seller.business_name}:{seller.category}"
    )
    try:
        result = client.register_seller(addr, profile_hash, int(round(seller.trust_score)))
    except Exception:  # pragma: no cover
        return False
    if not result:
        return False
    seller.onchain_registered = True
    client.persist_record(
        db,
        event_type=ChainEventType.SELLER_REGISTERED,
        result=result,
        seller_id=seller.id,
    )
    db.commit()
    return True


def _mirror_onchain(db: Session, seller: Seller, score: float) -> None:
    """Best-effort write of the trust score to the TrustRegistry contract.

    Failure to reach the chain must never break the marketplace, so this is
    wrapped defensively; the DB score remains authoritative for the UI and the
    on-chain copy is the tamper-evident audit record.
    """
    from app.blockchain.client import get_chain_client

    client = get_chain_client()
    seller_identity = client.seller_identity_address(seller)
    if not client.available or not seller_identity:
        return
    if not ensure_seller_onchain(db, seller):
        return
    try:
        result = client.update_trust_score(seller_identity, int(round(score)))
    except Exception:  # pragma: no cover - network dependent
        return
    if not result:
        return

    row = get_or_create_trust_row(db, seller.id)
    row.onchain_score = int(round(score))
    row.onchain_tx_hash = result["tx_hash"]
    client.persist_record(
        db,
        event_type=ChainEventType.TRUST_SCORE_UPDATED,
        result=result,
        seller_id=seller.id,
    )
