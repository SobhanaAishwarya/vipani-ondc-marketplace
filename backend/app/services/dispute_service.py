"""Automated dispute resolution (assignment Section 17).

This is an ACADEMIC automated dispute-resolution mechanism. It is NOT legally
binding arbitration and makes no claim to be.

THE DECISION ENGINE
-------------------
On a new dispute the engine gathers seven pieces of evidence, converts each to
a signed vote in the range -1 (favours the seller) .. +1 (favours the buyer),
weights them, and sums to a single score in roughly -1..+1:

  evidence                         weight   favours buyer when...
  --------------------------------------------------------------------------
  order status                      0.28    order never shipped / not delivered
  seller trust score                0.20    the seller's trust score is low
  fraud score on the order          0.14    the order was flagged risky
  seller's dispute history          0.12    the seller loses disputes often
  buyer's dispute history           0.14    (inverted) the buyer disputes rarely
  evidence quality                  0.07    the buyer's submission is more
                                            substantive than the seller's reply
  order value                       0.05    (inverted) very large values get
                                            escalated rather than auto-decided

  score >= +0.35  ->  REFUND_BUYER
  score <= -0.35  ->  RELEASE_SELLER
  otherwise       ->  ESCALATE_ADMIN   (ambiguous: a human decides)

High-value orders and orders where both parties look bad are deliberately
routed to a human rather than auto-decided, which is the responsible default
for an automated system.

The outcome is executed on chain: MarketplaceEscrow.resolveDispute() moves the
funds, and TrustRegistry.recordDispute() anchors the outcome so the resolution
cannot later be quietly rewritten.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone

from sqlalchemy import func
from sqlalchemy.orm import Session

from app.models.models import (
    ChainEventType,
    Dispute,
    DisputeResolution,
    DisputeStatus,
    Order,
    OrderStatus,
    Seller,
    TransactionStatus,
)

REFUND_THRESHOLD = 0.35
RELEASE_THRESHOLD = -0.35
HIGH_VALUE_ESCALATION = 100_000.0  # currency units above which a human decides

WEIGHTS = {
    "order_status": 0.28,
    "seller_trust": 0.20,
    "fraud_score": 0.14,
    "seller_history": 0.12,
    "buyer_history": 0.14,
    "evidence_quality": 0.07,
    "order_value": 0.05,
}

# How strongly each order status suggests the buyer is right.
STATUS_VOTES = {
    OrderStatus.CONFIRMED: 0.85,     # paid but never shipped
    OrderStatus.AWAITING_PAYMENT: 0.20,
    OrderStatus.SHIPPED: 0.25,       # in transit - genuinely ambiguous
    OrderStatus.DELIVERED: -0.55,    # marked delivered: leans seller
    OrderStatus.COMPLETED: -0.75,
    OrderStatus.DISPUTED: 0.30,
    OrderStatus.CANCELLED: 0.60,
    OrderStatus.FRAUD_FLAGGED: 0.40,
    OrderStatus.REFUNDED: 0.0,
    OrderStatus.CREATED: 0.5,
}


@dataclass
class Decision:
    resolution: DisputeResolution
    score: float
    confidence: float
    reasons: list[str]
    evidence: dict

    def explain(self) -> str:
        return " | ".join(self.reasons)


def _evidence_quality(text: str) -> float:
    """Crude but transparent proxy: length + specificity markers."""
    if not text:
        return 0.0
    words = len(text.split())
    score = min(1.0, words / 40.0)
    markers = ("tracking", "receipt", "photo", "invoice", "screenshot", "courier", "email")
    if any(m in text.lower() for m in markers):
        score = min(1.0, score + 0.3)
    return score


def decide(db: Session, dispute: Dispute) -> Decision:
    order = db.get(Order, dispute.order_id)
    seller = db.get(Seller, dispute.seller_id)
    if order is None or seller is None:
        raise ValueError("Dispute is not linked to a valid order/seller")

    trust = seller.trust
    reasons: list[str] = []

    # 1. order status
    status_vote = STATUS_VOTES.get(order.status, 0.0)
    if status_vote > 0.4:
        reasons.append(f"Order status '{order.status.value}' suggests the buyer did not receive the item")
    elif status_vote < -0.4:
        reasons.append(f"Order status '{order.status.value}' indicates the seller fulfilled the order")

    # 2. seller trust (100 -> -1 favours seller; 0 -> +1 favours buyer)
    trust_vote = (50.0 - float(seller.trust_score)) / 50.0
    if seller.trust_score < 40:
        reasons.append(f"Seller trust score is low ({seller.trust_score:.0f}/100)")
    elif seller.trust_score >= 80:
        reasons.append(f"Seller has a strong trust score ({seller.trust_score:.0f}/100)")

    # 3. fraud score on this order
    fraud = float(order.fraud_score or 0.0)
    fraud_vote = min(1.0, fraud * 1.5)
    if fraud >= 0.5:
        reasons.append(f"Order was scored high-risk by the fraud model ({fraud:.0%})")

    # 4. seller dispute history
    seller_disputes = int(trust.disputes) if trust else 0
    seller_lost = int(trust.disputes_lost) if trust else 0
    loss_rate = seller_lost / seller_disputes if seller_disputes else 0.0
    seller_history_vote = (2 * loss_rate - 1) if seller_disputes >= 2 else 0.0
    if seller_disputes >= 2 and loss_rate > 0.6:
        reasons.append(f"Seller has lost {seller_lost} of {seller_disputes} previous disputes")

    # 5. buyer dispute history (a serial disputer weakens their own case)
    buyer_orders = (
        db.query(func.count(Order.id)).filter(Order.buyer_id == dispute.buyer_id).scalar() or 0
    )
    buyer_disputes = (
        db.query(func.count(Dispute.id)).filter(Dispute.buyer_id == dispute.buyer_id).scalar() or 0
    )
    buyer_rate = buyer_disputes / max(1, buyer_orders)
    buyer_history_vote = 1.0 - min(2.0, buyer_rate * 4)
    if buyer_rate > 0.4 and buyer_orders >= 3:
        reasons.append(
            f"Buyer has disputed {buyer_disputes} of {buyer_orders} orders "
            f"({buyer_rate:.0%}) - unusually high"
        )

    # 6. evidence quality - a CONTEST between the two submissions.
    # Judging the buyer's evidence in isolation would mean a seller who answers
    # in detail gains nothing from doing so. Scoring the difference means the
    # seller's reply genuinely moves the decision.
    quality = _evidence_quality(dispute.evidence)
    seller_quality = _evidence_quality(dispute.seller_response or "")
    evidence_vote = quality - seller_quality  # already within [-1, +1]

    if dispute.seller_response:
        if seller_quality >= 0.6:
            reasons.append("Seller replied with detailed counter-evidence")
        elif seller_quality < 0.2:
            reasons.append("Seller replied, but with little supporting detail")
    else:
        reasons.append("Seller has not responded to this dispute")

    if quality >= 0.6:
        reasons.append("Buyer supplied detailed supporting evidence")
    elif quality < 0.2:
        reasons.append("Buyer supplied little supporting evidence")

    # 7. order value (large values lean toward human review, not auto-refund)
    value_vote = -min(1.0, float(order.amount) / HIGH_VALUE_ESCALATION)

    score = (
        WEIGHTS["order_status"] * status_vote
        + WEIGHTS["seller_trust"] * trust_vote
        + WEIGHTS["fraud_score"] * fraud_vote
        + WEIGHTS["seller_history"] * seller_history_vote
        + WEIGHTS["buyer_history"] * buyer_history_vote
        + WEIGHTS["evidence_quality"] * evidence_vote
        + WEIGHTS["order_value"] * value_vote
    )

    if float(order.amount) >= HIGH_VALUE_ESCALATION:
        resolution = DisputeResolution.ESCALATE_ADMIN
        reasons.append(
            f"Order value ({order.amount:,.0f}) exceeds the automatic-decision "
            "ceiling, so a human reviewer decides"
        )
    elif score >= REFUND_THRESHOLD:
        resolution = DisputeResolution.REFUND_BUYER
    elif score <= RELEASE_THRESHOLD:
        resolution = DisputeResolution.RELEASE_SELLER
    else:
        resolution = DisputeResolution.ESCALATE_ADMIN
        reasons.append(
            f"Evidence is balanced (score {score:+.2f} inside the "
            f"[{RELEASE_THRESHOLD:+.2f}, {REFUND_THRESHOLD:+.2f}] uncertainty band), "
            "so the case is escalated to an administrator"
        )

    if not reasons:
        reasons.append("No strong signal in either direction")

    return Decision(
        resolution=resolution,
        score=round(score, 4),
        confidence=round(min(1.0, abs(score) / REFUND_THRESHOLD), 4),
        reasons=reasons,
        evidence={
            "order_status": order.status.value,
            "status_vote": round(status_vote, 3),
            "seller_trust_score": round(float(seller.trust_score), 2),
            "seller_trust_vote": round(trust_vote, 3),
            "order_fraud_score": round(fraud, 4),
            "fraud_vote": round(fraud_vote, 3),
            "seller_previous_disputes": seller_disputes,
            "seller_disputes_lost": seller_lost,
            "seller_history_vote": round(seller_history_vote, 3),
            "buyer_orders": buyer_orders,
            "buyer_disputes": buyer_disputes,
            "buyer_history_vote": round(buyer_history_vote, 3),
            "buyer_evidence_quality": round(quality, 3),
            "seller_response_quality": round(seller_quality, 3),
            "seller_responded": bool(dispute.seller_response),
            "evidence_quality": round(quality, 3),
            "order_amount": float(order.amount),
            "weights": WEIGHTS,
            "thresholds": {
                "refund_buyer": REFUND_THRESHOLD,
                "release_seller": RELEASE_THRESHOLD,
                "high_value_escalation": HIGH_VALUE_ESCALATION,
            },
        },
    )


# --------------------------------------------------------------------------- #
# Execution
# --------------------------------------------------------------------------- #
ESCROW_RESOLUTION_CODE = {
    DisputeResolution.REFUND_BUYER: 0,
    DisputeResolution.RELEASE_SELLER: 1,
    DisputeResolution.PARTIAL_REFUND: 2,
}

CHAIN_OUTCOME_CODE = {
    DisputeResolution.REFUND_BUYER: 1,
    DisputeResolution.RELEASE_SELLER: 2,
    DisputeResolution.ESCALATE_ADMIN: 3,
    DisputeResolution.PARTIAL_REFUND: 1,
}


def apply_resolution(
    db: Session,
    dispute: Dispute,
    resolution: DisputeResolution,
    *,
    decided_by: str,
    note: str = "",
) -> Dispute:
    """Persist the outcome, move the escrowed funds, anchor it on chain."""
    from app.blockchain.client import get_chain_client
    from app.services.trust_service import recalculate_seller_trust

    order = db.get(Order, dispute.order_id)
    seller = db.get(Seller, dispute.seller_id)

    dispute.resolution = resolution
    dispute.resolution_reason = note
    dispute.decided_by = decided_by

    if resolution == DisputeResolution.ESCALATE_ADMIN:
        dispute.status = DisputeStatus.ESCALATED
        db.commit()
        return dispute

    dispute.status = DisputeStatus.RESOLVED
    dispute.resolved_at = datetime.now(timezone.utc).replace(tzinfo=None)

    if order is not None:
        if resolution in (DisputeResolution.REFUND_BUYER, DisputeResolution.PARTIAL_REFUND):
            order.status = OrderStatus.REFUNDED
            if order.transaction:
                order.transaction.transaction_status = TransactionStatus.REFUNDED
        else:
            order.status = OrderStatus.COMPLETED

    client = get_chain_client()

    # 1. move the money in the escrow contract
    if client.available and order is not None and order.escrow_order_id:
        try:
            result = client.resolve_escrow_dispute(
                order.escrow_order_id, ESCROW_RESOLUTION_CODE[resolution], 0
            )
        except Exception:  # pragma: no cover
            result = None
        if result:
            dispute.onchain_tx_hash = result["tx_hash"]
            client.persist_record(
                db,
                event_type=(
                    ChainEventType.ESCROW_REFUNDED
                    if resolution != DisputeResolution.RELEASE_SELLER
                    else ChainEventType.ESCROW_RELEASED
                ),
                result=result,
                order_id=order.id,
                seller_id=dispute.seller_id,
            )

    # 2. anchor the outcome in the trust registry, identifying the seller by
    #    their wallet when they have one and by their derived identity if not
    seller_identity = client.seller_identity_address(seller) if seller else None
    if client.available and seller_identity and order is not None:
        try:
            chain_result = client.record_dispute(
                seller_identity, order.id, CHAIN_OUTCOME_CODE[resolution]
            )
        except Exception:  # pragma: no cover
            chain_result = None
        if chain_result:
            if not dispute.onchain_tx_hash:
                dispute.onchain_tx_hash = chain_result["tx_hash"]
            client.persist_record(
                db,
                event_type=ChainEventType.DISPUTE_RECORDED,
                result=chain_result,
                order_id=order.id,
                seller_id=dispute.seller_id,
            )

    db.commit()

    # 3. the outcome changes the seller's trust score
    recalculate_seller_trust(db, dispute.seller_id)
    db.refresh(dispute)
    return dispute


def open_dispute_onchain(db: Session, dispute: Dispute) -> None:
    """Record that a dispute was OPENED (outcome code 0) on the registry."""
    from app.blockchain.client import get_chain_client

    seller = db.get(Seller, dispute.seller_id)
    client = get_chain_client()
    seller_identity = client.seller_identity_address(seller) if seller else None
    if not client.available or not seller_identity:
        return
    from app.services.trust_service import ensure_seller_onchain

    if not ensure_seller_onchain(db, seller):
        return
    try:
        result = client.record_dispute(seller_identity, dispute.order_id, 0)
    except Exception:  # pragma: no cover
        return
    if result:
        client.persist_record(
            db,
            event_type=ChainEventType.DISPUTE_RECORDED,
            result=result,
            order_id=dispute.order_id,
            seller_id=dispute.seller_id,
        )
        db.commit()
