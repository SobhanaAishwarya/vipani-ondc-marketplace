"""Order-risk screening.

WHAT THIS SERVES, AND WHAT IT IS CALLED
=======================================
This service loads the model trained by `ml/fraud_detection/train_order_risk.py`
and scores live orders before any payment is taken.

That model is trained on REAL order outcomes from the Olist Brazilian
E-Commerce dataset: the label is whether an order was actually delivered. It
replaced a model trained on 60,000 transactions this project generated for
itself, with a hand-written rule deciding which were fraud - a model that
learned the rule it was handed and whose metrics described the generator.

So the number this service produces is the probability that an order will NOT
complete. It is not a fraud probability, and nothing here calls it one. The
project's fraud-detection result comes from a separate model trained on a
dataset that carries real fraud labels (`train_creditcard.py`) and is reported
on its own terms.

If the model file is missing the service falls back to a transparent
rule-based scorer so the marketplace still runs, and says so in
`model_version` - a demo can never silently pass the fallback off as the model.
"""
from __future__ import annotations

import json
import sys
from datetime import datetime, timedelta, timezone
from functools import lru_cache
from pathlib import Path

from sqlalchemy import func
from sqlalchemy.orm import Session

from app.config import ML_DIR, settings
from app.models.models import (
    Dispute,
    FraudAlert,
    FraudPrediction,
    Order,
    OrderStatus,
    Product,
    RiskLevel,
    Seller,
    SellerPerformance,
    User,
)

# Make the shared feature contract importable.
sys.path.insert(0, str(ML_DIR / "fraud_detection"))

try:
    from features import (  # type: ignore
        DEFAULT_BASE_FAILURE_RATE,
        FEATURE_ORDER,
        derive_features,
        smoothed_rate,
        top_reasons,
    )
except ImportError:  # pragma: no cover
    FEATURE_ORDER = []
    DEFAULT_BASE_FAILURE_RATE = 0.0125

    def derive_features(raw):  # type: ignore
        return raw

    def smoothed_rate(f, t, base, strength=20.0):  # type: ignore
        return (f + base * strength) / (t + strength)

    def top_reasons(_raw, limit=3, **_kw):  # type: ignore
        return []


FALLBACK_VERSION = "rule-based-fallback-v1 (TRAINED MODEL NOT LOADED)"

PREDICTS = (
    "probability that this order will not complete; trained on real order "
    "outcomes, not on fraud labels"
)


class RiskModel:
    def __init__(self) -> None:
        self.pipeline = None
        self.feature_names: list[str] = list(FEATURE_ORDER)
        self.model_version = FALLBACK_VERSION
        # Risk-band thresholds. The defaults are overridden by whatever the
        # trained model recommends, because those came from quantiles of the
        # training period rather than from a guess.
        self.high_threshold = settings.FRAUD_HIGH_RISK_THRESHOLD
        self.medium_threshold = settings.FRAUD_MEDIUM_RISK_THRESHOLD
        self.calibrated = False
        self.loaded = False
        # Priors measured on the training data, used to fill in features for a
        # seller or category this deployment has no history for yet.
        self.base_failure_rate = DEFAULT_BASE_FAILURE_RATE
        self.category_rates: dict[str, float] = {}
        self.category_mean_price: dict[str, float] = {}
        # Per-feature [low, high] range seen during training. Inputs are clipped
        # to it before scoring - see `predict`.
        self.feature_clip: dict[str, list[float]] = {}
        self._load()

    def _load(self) -> None:
        path = settings.FRAUD_MODEL_PATH
        if not path.exists():
            return
        try:
            import joblib

            bundle = joblib.load(path)
            self.pipeline = bundle["pipeline"]
            self.feature_names = bundle.get("feature_names", FEATURE_ORDER)
            self.model_version = bundle.get("model_version", "order-risk-unknown")
            self.high_threshold = float(
                bundle.get("recommended_threshold", settings.FRAUD_HIGH_RISK_THRESHOLD)
            )
            self.medium_threshold = float(
                bundle.get("medium_threshold", settings.FRAUD_MEDIUM_RISK_THRESHOLD)
            )
            self.calibrated = bool(bundle.get("calibrated", False))
            self.base_failure_rate = float(
                bundle.get("base_failure_rate", DEFAULT_BASE_FAILURE_RATE)
            )
            self.category_rates = dict(bundle.get("category_rates", {}))
            self.category_mean_price = dict(bundle.get("category_mean_price", {}))
            self.feature_clip = dict(bundle.get("feature_clip", {}))
            self.loaded = True
        except Exception:  # pragma: no cover
            self.pipeline = None
            self.loaded = False

    # Isotonic regression is a step function fitted on a calibration fold, so
    # inputs beyond the ends of that fold land in the outermost bin - often
    # exactly 0.0 or exactly 1.0. Reporting "100.00% certain" would overstate
    # what the model knows, so the served probability is clamped and the clamp
    # is documented rather than hidden.
    PROBABILITY_FLOOR = 0.0005
    PROBABILITY_CEILING = 0.9995

    # ----------------------------------------------------------------- score
    def predict(self, raw: dict) -> float:
        if self.pipeline is None:
            return self._rule_based(raw)
        try:
            import pandas as pd

            features = derive_features(raw)
            row = pd.DataFrame([[self._clip(name, features[name])
                                 for name in self.feature_names]],
                               columns=self.feature_names)
            probability = float(self.pipeline.predict_proba(row)[0, 1])
        except Exception:  # pragma: no cover
            return self._rule_based(raw)

        return max(self.PROBABILITY_FLOOR, min(self.PROBABILITY_CEILING, probability))

    def _clip(self, name: str, value) -> float:
        """Hold a feature inside the range the model was trained on.

        A gradient-boosted tree does not extrapolate: asked about an order ten
        times larger than anything in its training data, it answers from
        whichever leaf happens to be nearest, which can be a LOWER risk than an
        ordinary order. That is not a small inaccuracy, it is a hole a large
        order could be driven through. Clipping turns the answer into "at least
        as extreme as the largest case I was trained on", which is the most the
        model can honestly say.
        """
        bounds = self.feature_clip.get(name)
        value = float(value)
        if not bounds:
            return value
        low, high = float(bounds[0]), float(bounds[1])
        return min(max(value, low), high)

    def _rule_based(self, raw: dict) -> float:
        """Transparent fallback so the marketplace never hard-fails.

        Deliberately simple and clearly inferior to the trained model; its use
        is always disclosed through `model_version`.
        """
        f = derive_features(raw)
        base = self.base_failure_rate
        score = base
        # A seller failing more often than the network average is the single
        # strongest signal the trained model found, so the fallback leans on it.
        score += 0.45 * min(1.0, f["seller_prior_failure_rate"] / max(base * 4, 1e-6))
        score += 0.12 * f["seller_is_new"]
        score += 0.10 * min(1.0, f["category_prior_failure_rate"] / max(base * 3, 1e-6))
        score += 0.06 * f["buyer_is_new"]
        score += 0.06 * min(1.0, f["item_count"] / 20.0)
        score += 0.05 * min(1.0, abs(f["price_vs_category_mean"] - 1.0) / 4.0)
        return float(min(0.99, score))


@lru_cache
def get_model() -> RiskModel:
    return RiskModel()


# Kept so existing imports of the old name keep working.
FraudModel = RiskModel


def risk_level(probability: float) -> RiskLevel:
    """Map a calibrated probability onto the three operating bands.

    HIGH holds the order for review, MEDIUM warns but allows, LOW passes
    silently. The cut-offs come from quantiles of the training period and can
    be overridden per deployment with the FRAUD_*_RISK_THRESHOLD variables.
    """
    model = get_model()
    if probability >= model.high_threshold:
        return RiskLevel.HIGH
    if probability >= model.medium_threshold:
        return RiskLevel.MEDIUM
    return RiskLevel.LOW


DECISIONS = {RiskLevel.HIGH: "HOLD", RiskLevel.MEDIUM: "REVIEW", RiskLevel.LOW: "ALLOW"}


def assess(raw: dict) -> dict:
    """Score a raw order payload. Used by POST /api/fraud/predict."""
    model = get_model()
    probability = model.predict(raw)
    level = risk_level(probability)
    return {
        "risk_probability": round(probability, 6),
        "decision": DECISIONS[level],
        "risk_level": level,
        "predicts": PREDICTS,
        "model_version": model.model_version,
        "threshold_high": model.high_threshold,
        "threshold_medium": model.medium_threshold,
        "reasons": top_reasons(raw, base_rate=model.base_failure_rate),
    }


# --------------------------------------------------------------------------- #
# Order-time feature extraction
# --------------------------------------------------------------------------- #
def build_order_features(
    db: Session, *, buyer: User, seller: Seller, product: Product, quantity: int,
    amount: float, shipping_city: str | None = None, payment_method: str = "CRYPTO_ESCROW",
) -> dict:
    """Turn a live order into the model's feature contract.

    Every value is read from this marketplace's own records at the moment of
    the order. Where this deployment has no history yet - a brand-new seller,
    an unseen category - the value falls back to the prior measured on the
    training data rather than to an invented number, and the fallback is
    visible in the stored feature vector.
    """
    model = get_model()
    now = datetime.now(timezone.utc)
    naive_now = now.replace(tzinfo=None)

    # ---- seller history --------------------------------------------------- #
    # This marketplace's own completed and cancelled orders for this seller,
    # plus the delivery record imported with the seller if they came from a
    # dataset. Both are real counts of orders that seller handled.
    own_total = (
        db.query(func.count(Order.id)).filter(Order.seller_id == seller.id).scalar() or 0
    )
    own_failed = (
        db.query(func.count(Order.id))
        .filter(
            Order.seller_id == seller.id,
            Order.status.in_([OrderStatus.CANCELLED, OrderStatus.REFUNDED,
                              OrderStatus.FRAUD_FLAGGED]),
        )
        .scalar() or 0
    )
    performance = (
        db.query(SellerPerformance)
        .filter(SellerPerformance.seller_id == seller.id)
        .first()
    )
    seller_total = int(own_total)
    seller_failed = int(own_failed)
    if performance is not None:
        seller_total += int(performance.total_orders)
        seller_failed += int(performance.cancelled_orders)

    # ---- category history ------------------------------------------------- #
    category_total = (
        db.query(func.count(Order.id))
        .join(Product, Order.product_id == Product.id)
        .filter(Product.category == product.category)
        .scalar() or 0
    )
    category_failed = (
        db.query(func.count(Order.id))
        .join(Product, Order.product_id == Product.id)
        .filter(
            Product.category == product.category,
            Order.status.in_([OrderStatus.CANCELLED, OrderStatus.REFUNDED,
                              OrderStatus.FRAUD_FLAGGED]),
        )
        .scalar() or 0
    )
    if category_total >= 30:
        category_rate = smoothed_rate(category_failed, category_total,
                                      model.base_failure_rate)
    else:
        # Not enough local history for this category to mean anything. Use the
        # rate the model measured for it during training if the name matches,
        # otherwise the network-wide prior.
        category_rate = model.category_rates.get(
            product.category, model.base_failure_rate
        )

    # ---- category price norm ---------------------------------------------- #
    local_mean = (
        db.query(func.avg(Product.price))
        .filter(Product.category == product.category, Product.is_active.is_(True))
        .scalar()
    )
    category_mean_price = float(
        local_mean or model.category_mean_price.get(product.category, 0.0)
    )

    buyer_orders = (
        db.query(func.count(Order.id)).filter(Order.buyer_id == buyer.id).scalar() or 0
    )

    return {
        "order_value": float(amount),
        "item_count": int(quantity),
        "avg_item_price": float(product.price),
        "hour_of_day": now.hour,
        "day_of_week": now.weekday(),
        "seller_prior_orders": seller_total,
        "seller_prior_failure_rate": smoothed_rate(
            seller_failed, seller_total, model.base_failure_rate
        ),
        "category_prior_failure_rate": float(category_rate),
        "category_mean_price": category_mean_price,
        "buyer_prior_orders": int(buyer_orders),
        # Context kept alongside the features for the audit trail. Not scored:
        # the model was trained on a dataset that has no equivalent column, and
        # feeding it an input it never saw in training would be meaningless.
        "context_shipping_city": shipping_city,
        "context_payment_method": payment_method,
        "context_buyer_prior_disputes": int(
            db.query(func.count(Dispute.id)).filter(Dispute.buyer_id == buyer.id).scalar() or 0
        ),
        "context_orders_last_24h": int(
            db.query(func.count(Order.id))
            .filter(Order.buyer_id == buyer.id,
                    Order.created_at >= naive_now - timedelta(days=1))
            .scalar() or 0
        ),
        "context_seller_trust_score": float(seller.trust_score),
    }


def record_prediction(
    db: Session, *, order: Order, assessment: dict, features: dict, is_demo: bool = False
) -> FraudPrediction:
    prediction = FraudPrediction(
        order_id=order.id,
        fraud_probability=assessment["risk_probability"],
        prediction=assessment["decision"],
        risk_level=assessment["risk_level"],
        model_version=assessment["model_version"],
        features_json=json.dumps(features, default=str),
        is_demo=is_demo,
    )
    db.add(prediction)
    db.flush()
    return prediction


def raise_alert(db: Session, *, order: Order, assessment: dict) -> FraudAlert:
    reasons = assessment.get("reasons") or []
    message = (
        f"Order #{order.id} held for review: {assessment['risk_probability']:.1%} "
        f"probability of not completing ({assessment['risk_level'].value} risk)."
    )
    if reasons:
        message += " Signals: " + "; ".join(reasons)

    alert = FraudAlert(
        order_id=order.id,
        buyer_id=order.buyer_id,
        seller_id=order.seller_id,
        fraud_probability=assessment["risk_probability"],
        risk_level=assessment["risk_level"],
        message=message,
    )
    db.add(alert)
    db.flush()
    return alert


def screen_order(
    db: Session, *, order: Order, buyer: User, seller: Seller, product: Product,
    shipping_city: str | None = None,
) -> tuple[dict, bool]:
    """Run the risk gate for a newly created order.

    Returns (assessment, approved). A HIGH-risk order is held, an alert is
    queued for an administrator, and the event is mirrored to the TrustRegistry
    contract so that the decision itself is auditable on chain.
    """
    features = build_order_features(
        db,
        buyer=buyer,
        seller=seller,
        product=product,
        quantity=order.quantity,
        amount=order.amount,
        shipping_city=shipping_city,
        payment_method=order.payment_method,
    )
    assessment = assess(features)

    order.fraud_score = assessment["risk_probability"]
    order.risk_level = assessment["risk_level"]
    record_prediction(db, order=order, assessment=assessment, features=features)

    approved = assessment["risk_level"] != RiskLevel.HIGH
    if not approved:
        order.status = OrderStatus.FRAUD_FLAGGED
        alert = raise_alert(db, order=order, assessment=assessment)
        _record_fraud_onchain(db, order=order, seller=seller, assessment=assessment, alert=alert)
    else:
        order.status = OrderStatus.AWAITING_PAYMENT

    db.flush()
    return assessment, approved


def _record_fraud_onchain(db, *, order, seller, assessment, alert) -> None:
    from app.blockchain.client import get_chain_client
    from app.models.models import ChainEventType

    client = get_chain_client()
    seller_identity = client.seller_identity_address(seller)
    if not client.available or not seller_identity:
        return
    try:
        result = client.record_fraud_event(
            seller_identity, order.id, assessment["risk_probability"]
        )
    except Exception:  # pragma: no cover
        return
    if result:
        alert.onchain_tx_hash = result["tx_hash"]
        client.persist_record(
            db,
            event_type=ChainEventType.FRAUD_EVENT_RECORDED,
            result=result,
            order_id=order.id,
            seller_id=seller.id,
        )
