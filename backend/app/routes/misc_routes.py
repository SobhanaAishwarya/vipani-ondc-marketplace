"""Recommendations, fraud, trust, disputes, sellers and analytics routes.

Grouped in one module because each router is small; every path from the
assignment's Section 21 API list is present.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import case, func
from sqlalchemy.orm import Session
from app.blockchain.client import keccak_hex

from app.auth.deps import bearer_scheme, get_current_seller, get_current_user, require_admin
from app.config import settings
from app.database.session import get_db
from app.models.models import (
    BlockchainRecord,
    Dispute,
    DisputeResolution,
    DisputeStatus,
    FraudAlert,
    FraudPrediction,
    Order,
    OrderStatus,
    Product,
    RecommendationEvent,
    RiskLevel,
    Seller,
    SellerPerformance,
    Transaction,
    TrustScore,
    User,
    UserRole,
    VerificationStatus,
)
from app.schemas.schemas import (
    DisputeCreate,
    DisputeOut,
    DisputeRespondRequest,
    DisputeResolveRequest,
    FraudPredictRequest,
    FraudPredictResponse,
    RecommendationFeedback,
    RecommendationItem,
    RecommendationResponse,
    SellerOut,
    SellerPerformanceOut,
    SellerUpdate,
    TrustBreakdown,
    TrustScoreOut,
)
from app.services import dispute_service, fraud_service, recommendation_service
from app.services.trust_service import compute_trust, recalculate_seller_trust

# --------------------------------------------------------------------------- #
# Recommendations
# --------------------------------------------------------------------------- #
recommendations_router = APIRouter(prefix="/api/recommendations", tags=["recommendations"])


def _item(scored) -> RecommendationItem:
    p = scored.product
    return RecommendationItem(
        product_id=p.id,
        product_name=p.name,
        category=p.category,
        price=p.price,
        currency=getattr(p, "currency", "INR"),
        rating=p.rating,
        image_url=p.image_url,
        seller_id=p.seller_id,
        seller_name=p.seller_name,
        seller_trust_score=p.seller_trust,
        recommendation_score=scored.recommendation_score,
        matching_score=scored.matching_score,
        reason=scored.reason,
        components=scored.components,
    )


@recommendations_router.get("", response_model=RecommendationResponse)
def my_recommendations(
    top_n: int = Query(default=10, ge=1, le=50),
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> RecommendationResponse:
    """Recommendations for whoever is signed in.

    The interface should never have to put a user id in a URL to ask for its
    own data; the token already says who is asking.
    """
    # Which arm this buyer belongs to. The KPI asks for a CTR improvement, and
    # that is a comparison - so a stable slice of buyers is served the
    # popularity baseline and both arms record impressions. Set
    # RECOMMENDATION_AB_SPLIT=0 to serve everyone the hybrid engine.
    arm = recommendation_service.assign_arm(user.id)
    if arm == recommendation_service.BASELINE_ARM:
        results = recommendation_service.baseline_for_user(db, user.id, top_n=top_n)
        strategy = recommendation_service.BASELINE_ARM
    else:
        results, strategy = recommendation_service.recommend_for_user(db, user.id, top_n=top_n)
    return RecommendationResponse(
        user_id=user.id,
        strategy=strategy,
        generated_at=datetime.now(timezone.utc),
        items=[_item(s) for s in results],
    )


@recommendations_router.get("/{user_id}", response_model=RecommendationResponse)
def recommend(
    user_id: int,
    top_n: int = Query(default=10, ge=1, le=50),
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> RecommendationResponse:
    if user.id != user_id and user.role != UserRole.ADMIN:
        raise HTTPException(
            status.HTTP_403_FORBIDDEN, "You can only request your own recommendations"
        )
    results, strategy = recommendation_service.recommend_for_user(db, user_id, top_n=top_n)
    return RecommendationResponse(
        user_id=user_id,
        strategy=strategy,
        generated_at=datetime.now(timezone.utc),
        items=[_item(s) for s in results],
    )


@recommendations_router.get("/baseline/popular", response_model=RecommendationResponse)
def popular_baseline(
    top_n: int = Query(default=10, ge=1, le=50),
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> RecommendationResponse:
    """The control arm: popularity only, no personalisation."""
    results = recommendation_service.baseline_for_user(db, user.id, top_n=top_n)
    return RecommendationResponse(
        user_id=user.id,
        strategy=recommendation_service.BASELINE_ARM,
        generated_at=datetime.now(timezone.utc),
        items=[_item(s) for s in results],
    )


@recommendations_router.get("/similar/{product_id}", response_model=RecommendationResponse)
def similar(
    product_id: int,
    top_n: int = Query(default=6, ge=1, le=20),
    creds=Depends(bearer_scheme),
    db: Session = Depends(get_db),
) -> RecommendationResponse:
    """Items like this one.

    Open to anyone, because it is a statement about the catalogue rather than
    about a person: it uses no signed-in history and reveals nothing about the
    viewer. Personalised recommendations, which do, stay behind a token.
    """
    from app.routes.products import _optional_user

    user = _optional_user(creds, db)
    results = recommendation_service.similar_to(db, product_id, top_n=top_n)
    return RecommendationResponse(
        user_id=user.id if user else 0,
        strategy="content-similarity",
        generated_at=datetime.now(timezone.utc),
        items=[_item(s) for s in results],
    )


@recommendations_router.post("/feedback", status_code=status.HTTP_204_NO_CONTENT)
def feedback(
    payload: RecommendationFeedback,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> None:
    recommendation_service.log_feedback(
        db, user.id, payload.product_id, payload.event, payload.strategy
    )


# --------------------------------------------------------------------------- #
# Fraud
# --------------------------------------------------------------------------- #
fraud_router = APIRouter(prefix="/api/fraud", tags=["fraud"])


@fraud_router.post("/predict", response_model=FraudPredictResponse)
def predict(
    payload: FraudPredictRequest,
    _: User = Depends(get_current_user),
) -> FraudPredictResponse:
    """Score an arbitrary transaction payload with the trained model.

    Requires a signed-in account. Left open, this is an unlimited oracle: an
    attacker could query it until they found a feature vector that scores below
    the block threshold, then shape real orders to match.
    """
    return FraudPredictResponse(**fraud_service.assess(payload.model_dump()))


@fraud_router.get("/model-info")
def model_info(user: User = Depends(get_current_user)) -> dict:
    """Model provenance. The decision thresholds are shown to admins only,
    because they are exactly what an attacker needs to calibrate an evasion."""
    model = fraud_service.get_model()
    is_admin = user.role == UserRole.ADMIN
    return {
        "loaded": model.loaded,
        "model_version": model.model_version,
        "feature_count": len(model.feature_names),
        "features": model.feature_names if is_admin else None,
        "high_risk_threshold": model.high_threshold if is_admin else None,
        "medium_risk_threshold": model.medium_threshold if is_admin else None,
        "probability_calibrated": model.calibrated,
        "predicts": fraud_service.PREDICTS,
        "trained_on": (
            "Real order outcomes from the Olist Brazilian E-Commerce dataset "
            "(CC BY-NC-SA 4.0). The label is whether an order was delivered."
        ),
        "note": (
            "Trained model in use"
            if model.loaded
            else "TRAINED MODEL NOT FOUND - using the transparent rule-based fallback. "
            "Run: python ml/fraud_detection/train_order_risk.py"
        ),
    }


@fraud_router.get("/alerts")
def alerts(
    _: User = Depends(require_admin),
    db: Session = Depends(get_db),
    limit: int = Query(default=100, ge=1, le=500),
) -> list[dict]:
    rows = db.query(FraudAlert).order_by(FraudAlert.created_at.desc()).limit(limit).all()
    out = []
    for a in rows:
        buyer = db.get(User, a.buyer_id)
        seller = db.get(Seller, a.seller_id)
        out.append(
            {
                "id": a.id,
                "order_id": a.order_id,
                "buyer_name": buyer.name if buyer else None,
                "seller_name": seller.business_name if seller else None,
                "fraud_probability": a.fraud_probability,
                "risk_level": a.risk_level.value,
                "message": a.message,
                "acknowledged": a.acknowledged,
                "onchain_tx_hash": a.onchain_tx_hash,
                "created_at": a.created_at.isoformat(),
            }
        )
    return out


@fraud_router.post("/alerts/{alert_id}/acknowledge", status_code=status.HTTP_204_NO_CONTENT)
def acknowledge(
    alert_id: int, _: User = Depends(require_admin), db: Session = Depends(get_db)
) -> None:
    alert = db.get(FraudAlert, alert_id)
    if alert is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Alert not found")
    alert.acknowledged = True
    db.commit()


# --------------------------------------------------------------------------- #
# Trust
# --------------------------------------------------------------------------- #
trust_router = APIRouter(prefix="/api/trust", tags=["trust"])


@trust_router.get("/seller/{seller_id}", response_model=TrustScoreOut)
def seller_trust(seller_id: int, db: Session = Depends(get_db)) -> TrustScoreOut:
    from app.blockchain.client import get_chain_client
    from app.services.trust_service import get_or_create_trust_row

    seller = db.get(Seller, seller_id)
    if seller is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Seller not found")

    row = get_or_create_trust_row(db, seller_id)
    db.commit()

    breakdown = compute_trust(
        successful=row.successful_transactions,
        cancelled=row.cancelled_transactions,
        disputes=row.disputes,
        disputes_lost=row.disputes_lost,
        fraud_flags=row.fraud_flags,
        average_rating=row.average_rating,
        verification=seller.verification_status,
    )

    onchain = None
    _identity = get_chain_client().seller_identity_address(seller)
    if _identity:
        onchain = get_chain_client().get_onchain_trust(_identity)

    # For a participant imported from a public dataset, say so and show the
    # observed behaviour the counters were built from. Without this the page
    # would present another marketplace's delivery record as this one's.
    performance_row = (
        db.query(SellerPerformance)
        .filter(SellerPerformance.seller_id == seller.id)
        .first()
    )

    return TrustScoreOut(
        seller_id=seller.id,
        business_name=seller.business_name,
        score=row.score,
        successful_transactions=row.successful_transactions,
        cancelled_transactions=row.cancelled_transactions,
        disputes=row.disputes,
        disputes_lost=row.disputes_lost,
        fraud_flags=row.fraud_flags,
        average_rating=round(row.average_rating, 2),
        verification_status=seller.verification_status,
        breakdown=TrustBreakdown(**breakdown.as_dict()),
        onchain_score=onchain,
        onchain_tx_hash=row.onchain_tx_hash,
        # "Verified" means the public ledger agrees with what this server says.
        onchain_verified=onchain is not None and abs(onchain - row.score) <= 1,
        updated_at=row.updated_at,
        source_type=seller.source_type,
        source_name=seller.source_name,
        source_url=seller.source_url,
        source_license=seller.source_license,
        is_demo=bool(seller.is_demo),
        performance=(
            SellerPerformanceOut.model_validate(performance_row)
            if performance_row is not None
            else None
        ),
    )


@trust_router.post("/seller/{seller_id}/recalculate", response_model=TrustScoreOut)
def recalculate(
    seller_id: int, _: User = Depends(require_admin), db: Session = Depends(get_db)
) -> TrustScoreOut:
    recalculate_seller_trust(db, seller_id)
    return seller_trust(seller_id, db)


# --------------------------------------------------------------------------- #
# Sellers
# --------------------------------------------------------------------------- #
sellers_router = APIRouter(prefix="/api/sellers", tags=["sellers"])


@sellers_router.get("", response_model=list[SellerOut])
def list_sellers(db: Session = Depends(get_db), limit: int = Query(default=100, ge=1, le=500)):
    rows = db.query(Seller).order_by(Seller.trust_score.desc()).limit(limit).all()
    return [SellerOut.model_validate(s) for s in rows]


@sellers_router.get("/me", response_model=SellerOut)
def my_seller_profile(seller: Seller = Depends(get_current_seller)) -> SellerOut:
    return SellerOut.model_validate(seller)


@sellers_router.put("/me", response_model=SellerOut)
def update_my_seller_profile(
    payload: SellerUpdate,
    seller: Seller = Depends(get_current_seller),
    db: Session = Depends(get_db),
) -> SellerOut:
    """Let a seller maintain their own storefront profile after registration.

    Changing the business name or category alters the profile that was hashed
    and anchored on chain at registration, so the seller is re-verified by an
    administrator: editing your shopfront must not silently preserve a
    verification badge that was granted for different details.
    """
    data = payload.model_dump(exclude_unset=True)
    identity_changed = any(
        field in data and data[field] and data[field] != getattr(seller, field)
        for field in ("business_name", "category")
    )

    for field, value in data.items():
        if value is not None:
            setattr(seller, field, value)

    if identity_changed and seller.verification_status == VerificationStatus.VERIFIED:
        seller.verification_status = VerificationStatus.PENDING

    db.commit()
    if identity_changed:
        recalculate_seller_trust(db, seller.id)
    db.refresh(seller)
    return SellerOut.model_validate(seller)


@sellers_router.get("/{seller_id}", response_model=SellerOut)
def get_seller(seller_id: int, db: Session = Depends(get_db)) -> SellerOut:
    seller = db.get(Seller, seller_id)
    if seller is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Seller not found")
    return SellerOut.model_validate(seller)


@sellers_router.post("/{seller_id}/verify", response_model=SellerOut)
def verify_seller(
    seller_id: int,
    new_status: VerificationStatus = Query(...),
    _: User = Depends(require_admin),
    db: Session = Depends(get_db),
) -> SellerOut:
    seller = db.get(Seller, seller_id)
    if seller is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Seller not found")
    seller.verification_status = new_status
    db.commit()
    recalculate_seller_trust(db, seller_id)
    db.refresh(seller)
    return SellerOut.model_validate(seller)


# --------------------------------------------------------------------------- #
# Disputes
# --------------------------------------------------------------------------- #
disputes_router = APIRouter(prefix="/api/disputes", tags=["disputes"])


def _dispute_out(db: Session, d: Dispute) -> DisputeOut:
    data = DisputeOut.model_validate(d)
    order = db.get(Order, d.order_id)
    buyer = db.get(User, d.buyer_id)
    seller = db.get(Seller, d.seller_id)
    data.order_amount = order.amount if order else None
    data.order_currency = order.currency if order else None
    data.buyer_name = buyer.name if buyer else None
    data.seller_name = seller.business_name if seller else None
    return data


@disputes_router.post("/prepare", response_model=dict)
def prepare_dispute(
    payload: DisputeCreate,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    """Validate a dispute and return what the buyer must sign in MetaMask.

    The escrow contract only lets the BUYER raise a dispute, so the browser
    calls MarketplaceEscrow.raiseDispute() itself - with the keccak256 hash of
    the evidence computed here, so the hash on chain and the hash in the
    database are guaranteed to be the same value. Nothing is written yet.
    """
    order = _dispute_precheck(db, payload, user)
    return {
        "order_id": order.id,
        "escrow_order_id": order.escrow_order_id,
        "evidence_hash": keccak_hex(payload.evidence),
        # A completed escrow order can no longer be disputed on chain.
        "raise_on_chain": bool(order.escrow_order_id)
        and order.status != OrderStatus.COMPLETED,
    }


def _dispute_precheck(db: Session, payload: DisputeCreate, user: User) -> Order:
    order = db.get(Order, payload.order_id)
    if order is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Order not found")
    if order.buyer_id != user.id:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Only the buyer can raise a dispute")
    if order.dispute is not None:
        raise HTTPException(status.HTTP_409_CONFLICT, "A dispute already exists for this order")
    if order.status in (OrderStatus.CREATED, OrderStatus.FRAUD_FLAGGED, OrderStatus.AWAITING_PAYMENT):
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            "This order has not been paid, so there is nothing to dispute",
        )
    return order


@disputes_router.post("", response_model=dict, status_code=status.HTTP_201_CREATED)
def open_dispute(
    payload: DisputeCreate,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    order = _dispute_precheck(db, payload, user)

    # The evidence text is hashed with keccak256 and the HASH is what goes on
    # chain - the private text stays in the database.
    dispute = Dispute(
        order_id=order.id,
        buyer_id=user.id,
        seller_id=order.seller_id,
        reason=payload.reason.strip(),
        evidence=payload.evidence.strip(),
        evidence_hash=keccak_hex(payload.evidence),
        status=DisputeStatus.OPEN,
    )
    db.add(dispute)
    order.status = OrderStatus.DISPUTED
    db.commit()
    db.refresh(dispute)

    dispute_service.open_dispute_onchain(db, dispute)

    # Automated decision engine
    decision = dispute_service.decide(db, dispute)
    dispute.status = DisputeStatus.UNDER_REVIEW
    db.commit()

    dispute = dispute_service.apply_resolution(
        db, dispute, decision.resolution, decided_by="ENGINE", note=decision.explain()
    )

    return {
        "dispute": _dispute_out(db, dispute).model_dump(),
        "decision": {
            "resolution": decision.resolution.value,
            "score": decision.score,
            "confidence": decision.confidence,
            "reasons": decision.reasons,
            "evidence": decision.evidence,
        },
        "note": (
            "This is an academic automated dispute-resolution mechanism, "
            "not legally binding arbitration."
        ),
    }


@disputes_router.get("", response_model=list[DisputeOut])
def list_disputes(
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
    status_filter: DisputeStatus | None = Query(default=None, alias="status"),
) -> list[DisputeOut]:
    query = db.query(Dispute)
    if user.role == UserRole.BUYER:
        query = query.filter(Dispute.buyer_id == user.id)
    elif user.role == UserRole.SELLER:
        seller = db.query(Seller).filter(Seller.user_id == user.id).first()
        if seller is None:
            return []
        query = query.filter(Dispute.seller_id == seller.id)
    if status_filter:
        query = query.filter(Dispute.status == status_filter)
    rows = query.order_by(Dispute.created_at.desc()).limit(200).all()
    return [_dispute_out(db, d) for d in rows]


@disputes_router.get("/{dispute_id}", response_model=dict)
def get_dispute(
    dispute_id: int,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    dispute = db.get(Dispute, dispute_id)
    if dispute is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Dispute not found")

    seller = db.get(Seller, dispute.seller_id)
    allowed = (
        user.role == UserRole.ADMIN
        or dispute.buyer_id == user.id
        or (seller and seller.user_id == user.id)
    )
    if not allowed:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "No access to this dispute")

    payload = {"dispute": _dispute_out(db, dispute).model_dump()}
    if dispute.status in (DisputeStatus.OPEN, DisputeStatus.UNDER_REVIEW, DisputeStatus.ESCALATED):
        decision = dispute_service.decide(db, dispute)
        payload["recommended_decision"] = {
            "resolution": decision.resolution.value,
            "score": decision.score,
            "confidence": decision.confidence,
            "reasons": decision.reasons,
            "evidence": decision.evidence,
        }
    payload["explorer_url"] = settings.explorer_tx_url(dispute.onchain_tx_hash or "") if dispute.onchain_tx_hash else None
    return payload


@disputes_router.post("/{dispute_id}/respond", response_model=dict)
def respond_to_dispute(
    dispute_id: int,
    payload: DisputeRespondRequest,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    """The seller's answer to a dispute raised against them.

    Deciding a dispute on the buyer's account alone is not a fair process, so
    the seller can put their side. The response is hashed with keccak256 like
    the buyer's evidence, and if the case has not yet been settled the decision
    engine is re-run with both submissions weighed against each other - so
    answering can genuinely change the outcome.
    """
    dispute = db.get(Dispute, dispute_id)
    if dispute is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Dispute not found")

    seller = db.get(Seller, dispute.seller_id)
    if not (seller and seller.user_id == user.id):
        raise HTTPException(
            status.HTTP_403_FORBIDDEN, "Only the seller named in this dispute can respond"
        )
    if dispute.seller_response:
        raise HTTPException(
            status.HTTP_409_CONFLICT, "You have already responded to this dispute"
        )
    if dispute.status == DisputeStatus.RESOLVED:
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            "This dispute has already been settled and the funds have moved",
        )

    response_text = payload.response.strip()
    dispute.seller_response = response_text
    dispute.seller_response_hash = keccak_hex(response_text)
    dispute.seller_responded_at = datetime.now(timezone.utc).replace(tzinfo=None)
    db.commit()

    # Re-run the engine now that both sides have been heard.
    decision = dispute_service.decide(db, dispute)
    reconsidered = False
    if dispute.status in (DisputeStatus.OPEN, DisputeStatus.UNDER_REVIEW,
                          DisputeStatus.ESCALATED):
        dispute = dispute_service.apply_resolution(
            db, dispute, decision.resolution,
            decided_by="ENGINE",
            note="Reassessed after the seller responded | " + decision.explain(),
        )
        reconsidered = True

    return {
        "dispute": _dispute_out(db, dispute).model_dump(),
        "reconsidered": reconsidered,
        "decision": {
            "resolution": decision.resolution.value,
            "score": decision.score,
            "confidence": decision.confidence,
            "reasons": decision.reasons,
            "evidence": decision.evidence,
        },
        "note": (
            "This is an academic automated dispute-resolution mechanism, "
            "not legally binding arbitration."
        ),
    }


@disputes_router.post("/{dispute_id}/resolve", response_model=DisputeOut)
def resolve_dispute(
    dispute_id: int,
    payload: DisputeResolveRequest,
    admin: User = Depends(require_admin),
    db: Session = Depends(get_db),
) -> DisputeOut:
    """Admin override / escalation handling."""
    dispute = db.get(Dispute, dispute_id)
    if dispute is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Dispute not found")
    if dispute.status == DisputeStatus.RESOLVED:
        raise HTTPException(status.HTTP_409_CONFLICT, "This dispute is already resolved")
    if payload.resolution == DisputeResolution.ESCALATE_ADMIN:
        raise HTTPException(
            status.HTTP_400_BAD_REQUEST,
            "An administrator must choose a final outcome, not escalate again",
        )

    dispute = dispute_service.apply_resolution(
        db, dispute, payload.resolution,
        decided_by=f"ADMIN:{admin.name}",
        note=payload.note or "Resolved by administrator",
    )
    return _dispute_out(db, dispute)


# --------------------------------------------------------------------------- #
# Analytics
# --------------------------------------------------------------------------- #
analytics_router = APIRouter(prefix="/api/analytics", tags=["analytics"])


@analytics_router.get("/overview")
def overview(_: User = Depends(require_admin), db: Session = Depends(get_db)) -> dict:
    # Order amounts are held in the currency of the catalogue item they were
    # placed against, and imported items keep their source dataset's currency.
    # Adding those together would produce a number in no currency at all, so
    # the total is reported per currency and the headline figure covers only
    # the platform's own currency.
    value_rows = (
        db.query(Order.currency, func.sum(Order.amount))
        .filter(Order.status.notin_([OrderStatus.FRAUD_FLAGGED, OrderStatus.CANCELLED]))
        .group_by(Order.currency)
        .all()
    )
    value_by_currency = {code: round(float(amount or 0.0), 2) for code, amount in value_rows}
    total_value = value_by_currency.get("INR", 0.0)

    impressions = db.query(func.count(RecommendationEvent.id)).scalar() or 0
    clicks = db.query(func.count(RecommendationEvent.id)).filter(
        RecommendationEvent.clicked.is_(True)
    ).scalar() or 0

    return {
        "total_users": db.query(func.count(User.id)).scalar() or 0,
        "total_buyers": db.query(func.count(User.id)).filter(User.role == UserRole.BUYER).scalar() or 0,
        "total_sellers": db.query(func.count(Seller.id)).scalar() or 0,
        "total_products": db.query(func.count(Product.id)).filter(Product.is_active.is_(True)).scalar() or 0,
        "total_orders": db.query(func.count(Order.id)).scalar() or 0,
        "total_transaction_value": round(float(total_value), 2),
        "transaction_value_by_currency": value_by_currency,
        "fraud_flagged_orders": db.query(func.count(Order.id)).filter(
            Order.status == OrderStatus.FRAUD_FLAGGED
        ).scalar() or 0,
        "average_trust_score": round(
            float(db.query(func.avg(Seller.trust_score)).scalar() or 0.0), 2
        ),
        "total_disputes": db.query(func.count(Dispute.id)).scalar() or 0,
        "resolved_disputes": db.query(func.count(Dispute.id)).filter(
            Dispute.status == DisputeStatus.RESOLVED
        ).scalar() or 0,
        "escalated_disputes": db.query(func.count(Dispute.id)).filter(
            Dispute.status == DisputeStatus.ESCALATED
        ).scalar() or 0,
        "blockchain_transactions": db.query(func.count(BlockchainRecord.id)).scalar() or 0,
        "recommendation_impressions": impressions,
        "recommendation_clicks": clicks,
        "recommendation_ctr": round(clicks / impressions, 4) if impressions else 0.0,
    }


@analytics_router.get("/fraud")
def fraud_analytics(_: User = Depends(require_admin), db: Session = Depends(get_db)) -> dict:
    by_level = dict(
        db.query(FraudPrediction.risk_level, func.count(FraudPrediction.id))
        .group_by(FraudPrediction.risk_level)
        .all()
    )
    model = fraud_service.get_model()

    total_orders = db.query(func.count(Order.id)).scalar() or 0
    flagged = db.query(func.count(Order.id)).filter(
        Order.status == OrderStatus.FRAUD_FLAGGED
    ).scalar() or 0

    # Dispute rate for orders the gate ALLOWED vs orders it would have allowed
    # had there been no gate (i.e. all orders). This is the evidence for the
    # "reduced transaction disputes" claim.
    allowed_orders = db.query(func.count(Order.id)).filter(
        Order.status != OrderStatus.FRAUD_FLAGGED
    ).scalar() or 0
    disputes_on_allowed = (
        db.query(func.count(Dispute.id))
        .join(Order, Dispute.order_id == Order.id)
        .filter(Order.status != OrderStatus.FRAUD_FLAGGED)
        .scalar()
        or 0
    )

    timeline = (
        db.query(
            func.date(FraudPrediction.timestamp).label("day"),
            func.count(FraudPrediction.id),
            func.sum(case((FraudPrediction.risk_level == RiskLevel.HIGH, 1), else_=0)),
        )
        .group_by("day")
        .order_by("day")
        .all()
    )

    return {
        "model_version": model.model_version,
        "model_loaded": model.loaded,
        "predictions_total": db.query(func.count(FraudPrediction.id)).scalar() or 0,
        "by_risk_level": {
            (k.value if hasattr(k, "value") else str(k)): v for k, v in by_level.items()
        },
        "orders_total": total_orders,
        "orders_flagged": flagged,
        "flag_rate": round(flagged / total_orders, 4) if total_orders else 0.0,
        "allowed_orders": allowed_orders,
        "disputes_on_allowed_orders": disputes_on_allowed,
        "dispute_rate_on_allowed": round(disputes_on_allowed / allowed_orders, 4)
        if allowed_orders
        else 0.0,
        "average_fraud_probability": round(
            float(db.query(func.avg(FraudPrediction.fraud_probability)).scalar() or 0.0), 4
        ),
        "timeline": [
            {"date": str(d), "predictions": int(n), "high_risk": int(h or 0)}
            for d, n, h in timeline
        ],
    }


@analytics_router.get("/recommendations")
def recommendation_analytics(
    _: User = Depends(require_admin), db: Session = Depends(get_db)
) -> dict:
    rows = (
        db.query(
            RecommendationEvent.strategy,
            func.count(RecommendationEvent.id),
            func.sum(case((RecommendationEvent.clicked.is_(True), 1), else_=0)),
            func.sum(case((RecommendationEvent.purchased.is_(True), 1), else_=0)),
        )
        .group_by(RecommendationEvent.strategy)
        .all()
    )
    by_strategy = []
    for strategy, impressions, clicks, purchases in rows:
        impressions = int(impressions or 0)
        clicks = int(clicks or 0)
        by_strategy.append(
            {
                "strategy": strategy,
                "impressions": impressions,
                "clicks": clicks,
                "purchases": int(purchases or 0),
                "ctr": round(clicks / impressions, 4) if impressions else 0.0,
            }
        )

    baseline = next(
        (s for s in by_strategy if "baseline" in s["strategy"] or "popularity-fallback" in s["strategy"]),
        None,
    )
    hybrid = next((s for s in by_strategy if s["strategy"].startswith("hybrid")), None)
    improvement = None
    if baseline and hybrid and baseline["ctr"] > 0:
        improvement = round(100 * (hybrid["ctr"] - baseline["ctr"]) / baseline["ctr"], 2)

    # The live figures are a real measurement of this deployment, and on a fresh
    # install they are zero, because nobody has used it yet. The offline study
    # is a different thing entirely - ranking quality against real purchase
    # histories - and is reported separately so the two are never conflated.
    return {
        "live": {
            "by_strategy": by_strategy,
            "live_ctr_improvement_percent": improvement,
            "note": (
                "Live figures count impressions and clicks produced by real use of "
                "this deployment only. They are empty until somebody uses it, and "
                "no simulated activity is added to fill them."
            ),
        },
        "offline_evaluation": _load_offline_ranking(),
    }


def _load_offline_ranking() -> dict | None:
    """The offline ranking evaluation, if it has been run.

    This replaced a simulated click-through-rate study. A CTR describes what
    real people clicked; the simulation had no real people, so the figure
    measured nothing and was withdrawn. What is published here is ranking
    quality against real purchase histories, labelled as exactly that.
    """
    import json

    from app.config import ML_DIR

    path = ML_DIR / "reports" / "ranking_evaluation.json"
    if not path.exists():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return None
    return {
        "DATA_LABEL": data.get("DATA_LABEL"),
        "metric_family": data.get("metric_family"),
        "dataset": data.get("dataset", {}).get("name"),
        "licence": data.get("dataset", {}).get("licence"),
        "protocol": data.get("protocol"),
        "results": data.get("results"),
        "headline": data.get("headline"),
        "limitations": data.get("limitations"),
        "generated_at": data.get("generated_at"),
    }


@analytics_router.get("/blockchain")
def blockchain_analytics(_: User = Depends(require_admin), db: Session = Depends(get_db)) -> dict:
    from app.blockchain.client import get_chain_client

    rows = db.query(BlockchainRecord).all()
    times = [r.processing_seconds for r in rows if r.processing_seconds is not None]
    by_event = dict(
        db.query(BlockchainRecord.event_type, func.count(BlockchainRecord.id))
        .group_by(BlockchainRecord.event_type)
        .all()
    )
    client = get_chain_client()

    return {
        "connected": client.available,
        "network": client.network,
        "chain_id": settings.chain_id,
        "trust_registry": client.trust_registry_address,
        "escrow": client.escrow_address,
        "total_onchain_writes": len(rows),
        "by_event_type": {
            (k.value if hasattr(k, "value") else str(k)): v for k, v in by_event.items()
        },
        "total_gas_used": sum(r.gas_used or 0 for r in rows),
        "processing_seconds": {
            "samples": len(times),
            "min": round(min(times), 4) if times else None,
            "mean": round(sum(times) / len(times), 4) if times else None,
            "max": round(max(times), 4) if times else None,
            "kpi_threshold_seconds": 30,
            "all_under_threshold": all(t < 30 for t in times) if times else None,
        },
    }


@analytics_router.get("/timeseries")
def timeseries(
    _: User = Depends(require_admin),
    db: Session = Depends(get_db),
    days: int = Query(default=30, ge=1, le=365),
) -> dict:
    since = datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(days=days)

    orders = (
        db.query(func.date(Order.created_at), func.count(Order.id), func.sum(Order.amount))
        .filter(Order.created_at >= since)
        .group_by(func.date(Order.created_at))
        .order_by(func.date(Order.created_at))
        .all()
    )
    disputes = (
        db.query(func.date(Dispute.created_at), func.count(Dispute.id))
        .filter(Dispute.created_at >= since)
        .group_by(func.date(Dispute.created_at))
        .order_by(func.date(Dispute.created_at))
        .all()
    )
    trust_distribution = [
        float(s.trust_score) for s in db.query(Seller).all()
    ]
    sellers = (
        db.query(Seller.business_name, Seller.trust_score, func.count(Order.id))
        .outerjoin(Order, Order.seller_id == Seller.id)
        .group_by(Seller.id)
        .order_by(Seller.trust_score.desc())
        .limit(10)
        .all()
    )

    return {
        "orders": [
            {"date": str(d), "count": int(c), "value": round(float(v or 0), 2)}
            for d, c, v in orders
        ],
        "disputes": [{"date": str(d), "count": int(c)} for d, c in disputes],
        "trust_score_distribution": trust_distribution,
        "top_sellers": [
            {"name": n, "trust_score": round(float(t), 2), "orders": int(o)}
            for n, t, o in sellers
        ],
    }


# --------------------------------------------------------------------------- #
# Admin
# --------------------------------------------------------------------------- #
admin_router = APIRouter(prefix="/api/admin", tags=["admin"])


@admin_router.get("/users")
def list_users(
    _: User = Depends(require_admin),
    db: Session = Depends(get_db),
    limit: int = Query(default=200, ge=1, le=1000),
) -> list[dict]:
    rows = db.query(User).order_by(User.created_at.desc()).limit(limit).all()
    return [
        {
            "id": u.id,
            "name": u.name,
            "email": u.email,
            "role": u.role.value,
            "wallet_address": u.wallet_address,
            "is_active": u.is_active,
            "is_demo": u.is_demo,
            "created_at": u.created_at.isoformat(),
        }
        for u in rows
    ]


@admin_router.get("/transactions")
def list_transactions(
    _: User = Depends(require_admin),
    db: Session = Depends(get_db),
    limit: int = Query(default=200, ge=1, le=1000),
) -> list[dict]:
    rows = db.query(Transaction).order_by(Transaction.created_at.desc()).limit(limit).all()
    out = []
    for t in rows:
        seller = db.get(Seller, t.seller_id)
        buyer = db.get(User, t.buyer_id)
        out.append(
            {
                "id": t.id,
                "order_id": t.order_id,
                "buyer_name": buyer.name if buyer else None,
                "seller_name": seller.business_name if seller else None,
                "amount": t.amount,
                "transaction_status": t.transaction_status.value,
                "fraud_score": t.fraud_score,
                "blockchain_hash": t.blockchain_hash,
                "block_number": t.block_number,
                "network": t.network,
                "processing_seconds": t.processing_seconds,
                "explorer_url": settings.explorer_tx_url(t.blockchain_hash)
                if t.blockchain_hash
                else None,
                "created_at": t.created_at.isoformat(),
            }
        )
    return out


@admin_router.get("/products")
def admin_list_products(
    _: User = Depends(require_admin),
    db: Session = Depends(get_db),
    limit: int = Query(default=500, ge=1, le=2000),
    include_inactive: bool = Query(default=True),
) -> list[dict]:
    """Full catalog view for the administrator, including delisted products."""
    query = db.query(Product, Seller).join(Seller, Product.seller_id == Seller.id)
    if not include_inactive:
        query = query.filter(Product.is_active.is_(True))
    rows = query.order_by(Product.created_at.desc()).limit(limit).all()
    return [
        {
            "id": p.id,
            "name": p.name,
            "category": p.category,
            "price": p.price,
            "stock": p.stock,
            "rating": p.rating,
            "rating_count": p.rating_count,
            "is_active": p.is_active,
            "is_demo": p.is_demo,
            "seller_id": s.id,
            "seller_name": s.business_name,
            "seller_trust_score": round(float(s.trust_score), 2),
            "verification_status": s.verification_status.value,
            "created_at": p.created_at.isoformat(),
        }
        for p, s in rows
    ]


@admin_router.get("/trust-scores")
def all_trust_scores(_: User = Depends(require_admin), db: Session = Depends(get_db)) -> list[dict]:
    rows = (
        db.query(Seller, TrustScore)
        .outerjoin(TrustScore, TrustScore.seller_id == Seller.id)
        .order_by(Seller.trust_score.desc())
        .all()
    )
    return [
        {
            "seller_id": s.id,
            "business_name": s.business_name,
            "category": s.category,
            "verification_status": s.verification_status.value,
            "trust_score": round(float(s.trust_score), 2),
            "successful_transactions": t.successful_transactions if t else 0,
            "cancelled_transactions": t.cancelled_transactions if t else 0,
            "disputes": t.disputes if t else 0,
            "fraud_flags": t.fraud_flags if t else 0,
            "average_rating": round(float(t.average_rating), 2) if t else 0.0,
            "onchain_score": t.onchain_score if t else None,
            "onchain_tx_hash": t.onchain_tx_hash if t else None,
        }
        for s, t in rows
    ]
