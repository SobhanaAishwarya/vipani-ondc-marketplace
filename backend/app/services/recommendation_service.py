"""Database-backed wrapper around the ML recommendation engine.

The engine itself (ml/recommendation/engine.py) is pure Python with no DB
dependency so it stays unit-testable; this module loads catalog + interaction
data out of the database, caches a fitted engine, and logs the impressions that
make the CTR metric measurable in the running application.
"""
from __future__ import annotations

import hashlib
import sys
import threading
import time
from datetime import datetime, timezone

from sqlalchemy.orm import Session

from app.config import ML_DIR
from app.models.models import (
    Product,
    RecommendationEvent,
    Seller,
    TrustScore,
    UserInteraction,
)

sys.path.insert(0, str(ML_DIR / "recommendation"))
from engine import Interaction, ProductRecord, RecommendationEngine  # noqa: E402

# The fitted engine is cached because TF-IDF + item-item similarity over the
# whole catalog is too expensive to rebuild on every request. It is invalidated
# whenever the catalog or the interaction log changes materially.
_CACHE: dict = {"engine": None, "built_at": 0.0, "signature": None}
_LOCK = threading.Lock()
CACHE_TTL_SECONDS = 120


def _signature(db: Session) -> tuple[int, int]:
    return (
        db.query(Product).count(),
        db.query(UserInteraction).count(),
    )


def _load_products(db: Session) -> list[ProductRecord]:
    rows = (
        db.query(Product, Seller, TrustScore)
        .join(Seller, Product.seller_id == Seller.id)
        .outerjoin(TrustScore, TrustScore.seller_id == Seller.id)
        .filter(Product.is_active.is_(True))
        .all()
    )
    records = []
    for product, seller, trust in rows:
        records.append(
            ProductRecord(
                id=product.id,
                name=product.name,
                category=product.category,
                description=product.description or "",
                price=float(product.price),
                currency=product.currency or "INR",
                rating=float(product.rating),
                rating_count=int(product.rating_count),
                stock=int(product.stock),
                seller_id=seller.id,
                seller_name=seller.business_name,
                seller_trust=float(seller.trust_score),
                seller_fraud_flags=int(trust.fraud_flags) if trust else 0,
                image_url=product.image_url,
            )
        )
    return records


def _load_interactions(db: Session, limit: int = 60_000) -> list[Interaction]:
    rows = (
        db.query(UserInteraction)
        .filter(UserInteraction.product_id.isnot(None))
        .order_by(UserInteraction.id.desc())
        .limit(limit)
        .all()
    )
    return [
        Interaction(
            buyer_id=r.buyer_id,
            product_id=r.product_id,
            interaction_type=r.interaction_type.value,
        )
        for r in rows
    ]


def get_engine(db: Session, force: bool = False) -> RecommendationEngine:
    with _LOCK:
        signature = _signature(db)
        fresh = (
            _CACHE["engine"] is not None
            and not force
            and _CACHE["signature"] == signature
            and (time.time() - _CACHE["built_at"]) < CACHE_TTL_SECONDS
        )
        if fresh:
            return _CACHE["engine"]

        engine = RecommendationEngine(_load_products(db), _load_interactions(db))
        _CACHE.update({"engine": engine, "built_at": time.time(), "signature": signature})
        return engine


def invalidate_cache() -> None:
    with _LOCK:
        _CACHE.update({"engine": None, "built_at": 0.0, "signature": None})


def recommend_for_user(
    db: Session, buyer_id: int, top_n: int = 10, log_impressions: bool = True
) -> tuple[list, str]:
    engine = get_engine(db)
    results = engine.recommend(buyer_id, top_n=top_n)

    history_len = len(engine._buyer_history(buyer_id))
    if history_len == 0:
        strategy = "popularity-fallback"
    elif engine.cf_usable:
        strategy = "hybrid(content+collaborative+popularity)"
    else:
        strategy = "hybrid(content+popularity)"

    if log_impressions and results:
        for item in results:
            db.add(
                RecommendationEvent(
                    buyer_id=buyer_id,
                    product_id=item.product.id,
                    strategy=strategy,
                    score=item.matching_score,
                    shown=True,
                )
            )
        db.commit()

    return results, strategy


HYBRID_ARM = "hybrid"
BASELINE_ARM = "popularity-baseline"


def assign_arm(buyer_id: int) -> str:
    """Which recommender arm this buyer sees, stably.

    Hashed rather than random: a buyer who saw the hybrid engine yesterday must
    see it today, or the two arms are not comparable. Hashed rather than
    "even ids get the baseline", because sequential ids correlate with signup
    order and therefore with how much history a buyer has - which is exactly
    what the hybrid engine is being judged on.
    """
    from app.config import settings

    split = max(0.0, min(1.0, float(settings.RECOMMENDATION_AB_SPLIT)))
    if split <= 0.0:
        return HYBRID_ARM
    if split >= 1.0:
        return BASELINE_ARM
    digest = hashlib.sha256(f"recsys-arm:{buyer_id}".encode()).digest()
    bucket = int.from_bytes(digest[:4], "big") / 0xFFFFFFFF
    return BASELINE_ARM if bucket < split else HYBRID_ARM


def baseline_for_user(db: Session, buyer_id: int | None = None, top_n: int = 10,
                      log_impressions: bool = True) -> list:
    """Popularity baseline - the control arm used by the CTR comparison.

    Impressions are logged here for the same reason they are logged for the
    hybrid arm: a click-through rate needs a denominator. Without this the
    control arm records clicks against nothing and its CTR is undefined.
    """
    results = get_engine(db).popular(top_n=top_n)
    if log_impressions and buyer_id:
        for item in results:
            db.add(
                RecommendationEvent(
                    buyer_id=buyer_id,
                    product_id=item.product.id,
                    strategy=BASELINE_ARM,
                    score=item.matching_score,
                    shown=True,
                )
            )
        db.commit()
    return results


def similar_to(db: Session, product_id: int, top_n: int = 6) -> list:
    return get_engine(db).similar_products(product_id, top_n=top_n)


def log_feedback(db: Session, buyer_id: int, product_id: int, event: str, strategy: str) -> bool:
    """Record a click or purchase against the most recent impression.

    CTR is only meaningful if a click is attributed to an impression that was
    actually shown, so we update the latest matching impression rather than
    creating a free-floating click row.
    """
    row = (
        db.query(RecommendationEvent)
        .filter(
            RecommendationEvent.buyer_id == buyer_id,
            RecommendationEvent.product_id == product_id,
            RecommendationEvent.shown.is_(True),
        )
        .order_by(RecommendationEvent.id.desc())
        .first()
    )
    if row is None:
        return False
    if event == "click":
        row.clicked = True
    elif event == "purchase":
        row.clicked = True
        row.purchased = True
    db.commit()
    return True


def log_interaction(
    db: Session, buyer_id: int, product_id: int | None, interaction_type, query: str | None = None
) -> None:
    db.add(
        UserInteraction(
            buyer_id=buyer_id,
            product_id=product_id,
            interaction_type=interaction_type,
            query=query,
            timestamp=datetime.now(timezone.utc).replace(tzinfo=None),
        )
    )
    db.commit()
