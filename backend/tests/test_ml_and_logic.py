"""Unit tests for the pure logic: trust formula, fraud model, recommender,
dispute decision engine. These are the parts a viva examiner is most likely to
probe, so they are tested in isolation from HTTP and the database."""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "ml" / "fraud_detection"))
sys.path.insert(0, str(ROOT / "ml" / "recommendation"))

from conftest import auth  # noqa: E402

from app.models.models import VerificationStatus  # noqa: E402
from app.services import fraud_service  # noqa: E402
from app.services.trust_service import NEUTRAL_START, compute_trust  # noqa: E402


# =========================================================== trust formula
def _trust(**kwargs):
    base = dict(successful=0, cancelled=0, disputes=0, disputes_lost=0,
                fraud_flags=0, average_rating=0.0,
                verification=VerificationStatus.UNVERIFIED)
    base.update(kwargs)
    return compute_trust(**base)


def test_new_seller_starts_near_the_neutral_baseline():
    result = _trust()
    assert 40 <= result.final_score <= 60, "cold start must be neither trusted nor blacklisted"


def test_verification_lifts_a_new_seller():
    unverified = _trust(verification=VerificationStatus.UNVERIFIED).final_score
    verified = _trust(verification=VerificationStatus.VERIFIED).final_score
    assert verified > unverified


def test_score_is_always_within_bounds():
    extremes = [
        _trust(successful=100000, average_rating=5.0, verification=VerificationStatus.VERIFIED),
        _trust(cancelled=100000, disputes=100000, disputes_lost=100000, fraud_flags=50),
        _trust(successful=1, cancelled=0, average_rating=5.0),
    ]
    for result in extremes:
        assert 0.0 <= result.final_score <= 100.0


def test_volume_matters_not_just_success_rate():
    """A perfect record over 2 orders must not beat a near-perfect one over 400."""
    tiny = _trust(successful=2, average_rating=5.0, verification=VerificationStatus.VERIFIED)
    large = _trust(successful=400, cancelled=12, average_rating=4.7,
                   verification=VerificationStatus.VERIFIED)
    assert large.final_score > tiny.final_score


def test_cancellations_reduce_the_score():
    clean = _trust(successful=50, average_rating=4.5).final_score
    messy = _trust(successful=50, cancelled=25, average_rating=4.5).final_score
    assert messy < clean


def test_disputes_reduce_the_score():
    clean = _trust(successful=50, average_rating=4.5).final_score
    disputed = _trust(successful=50, disputes=15, disputes_lost=12, average_rating=4.5).final_score
    assert disputed < clean


def test_fraud_flags_are_heavily_penalised_and_decay():
    none = _trust(successful=50, average_rating=4.5).final_score
    one = _trust(successful=50, average_rating=4.5, fraud_flags=1).final_score
    five = _trust(successful=50, average_rating=4.5, fraud_flags=5).final_score
    assert none > one > five
    # the first flag should hurt more than the fifth
    assert (none - one) > (_trust(successful=50, average_rating=4.5, fraud_flags=4).final_score - five)


def test_components_sum_to_the_raw_total():
    r = _trust(successful=40, cancelled=3, disputes=2, disputes_lost=1,
               fraud_flags=1, average_rating=4.2, verification=VerificationStatus.VERIFIED)
    total = (r.transaction_component + r.rating_component + r.verification_component
             + r.dispute_component + r.fraud_component)
    assert abs(total - r.raw_total) < 0.05


def test_formula_is_deterministic():
    a = _trust(successful=10, average_rating=4.0)
    b = _trust(successful=10, average_rating=4.0)
    assert a.final_score == b.final_score


# ============================================================ risk features
def test_feature_vector_matches_the_declared_order():
    from features import FEATURE_ORDER, derive_features, to_vector

    raw = {"order_value": 1000, "avg_item_price": 1000, "item_count": 1, "hour_of_day": 10}
    derived = derive_features(raw)
    vector = to_vector(raw)
    assert len(vector) == len(FEATURE_ORDER)
    for i, name in enumerate(FEATURE_ORDER):
        assert vector[i] == pytest.approx(float(derived[name]))


def test_derived_flags_are_computed_correctly():
    from features import derive_features

    night = derive_features({"order_value": 100, "hour_of_day": 3})
    assert night["is_night"] == 1
    assert derive_features({"order_value": 100, "hour_of_day": 13})["is_night"] == 0

    assert derive_features({"order_value": 1, "day_of_week": 6})["is_weekend"] == 1
    assert derive_features({"order_value": 1, "day_of_week": 2})["is_weekend"] == 0

    assert derive_features({"order_value": 1, "seller_prior_orders": 1})["seller_is_new"] == 1
    assert derive_features({"order_value": 1, "seller_prior_orders": 400})["seller_is_new"] == 0
    assert derive_features({"order_value": 1, "buyer_prior_orders": 0})["buyer_is_new"] == 1


def test_price_ratio_never_divides_by_zero():
    """An unseen category has no mean price. That must not raise, and it must
    not invent a ratio either - it reports 'exactly at the norm'."""
    from features import derive_features

    unseen = derive_features({"order_value": 500, "avg_item_price": 500,
                              "category_mean_price": 0.0})
    assert unseen["price_vs_category_mean"] == 1.0

    known = derive_features({"order_value": 500, "avg_item_price": 500,
                             "category_mean_price": 100.0})
    assert known["price_vs_category_mean"] == pytest.approx(5.0)


def test_small_samples_are_pulled_toward_the_base_rate():
    """One failure out of one order does not make a 100%-failure seller."""
    from features import smoothed_rate

    base = 0.02
    novice = smoothed_rate(failures=1, total=1, base_rate=base)
    assert novice < 0.15, "a single bad order must not dominate the rate"
    assert novice > base, "but it must still move the number upward"

    established = smoothed_rate(failures=50, total=100, base_rate=base)
    assert established > 0.35, "with real history the evidence should dominate the prior"

    assert smoothed_rate(0, 0, base) == pytest.approx(base)


# ================================================================ the model
def test_model_is_loaded_not_the_fallback():
    model = fraud_service.get_model()
    assert model.loaded, (
        "The trained order-risk model was not found. "
        "Run: python ml/fraud_detection/train_order_risk.py"
    )
    assert "FALLBACK" not in model.model_version


def test_the_model_does_not_claim_to_detect_fraud():
    """Guard on the honesty of the label. The dataset behind this model has no
    fraud column, so neither the version string nor the response may imply one."""
    result = fraud_service.assess({"order_value": 100, "avg_item_price": 100})
    assert "fraud" not in result["model_version"].lower()
    assert "not complete" in result["predicts"]
    assert "fraud_probability" not in result


def test_probability_is_always_a_valid_probability():
    cases = [
        {"order_value": 1, "avg_item_price": 1},
        {"order_value": 1e6, "avg_item_price": 1e6, "item_count": 500,
         "seller_prior_failure_rate": 1.0},
        {"order_value": 500, "avg_item_price": 500, "seller_prior_orders": 9000,
         "buyer_prior_orders": 400},
    ]
    for raw in cases:
        p = fraud_service.assess(raw)["risk_probability"]
        assert 0.0 <= p <= 1.0


def test_probability_is_never_absolutely_certain():
    """Isotonic calibration saturates; the service must not report 0% or 100%."""
    extreme = fraud_service.assess({
        "order_value": 5e6, "avg_item_price": 5e6, "item_count": 900, "hour_of_day": 3,
        "seller_prior_orders": 0, "seller_prior_failure_rate": 1.0,
        "category_prior_failure_rate": 1.0, "category_mean_price": 1.0,
        "buyer_prior_orders": 0,
    })
    assert 0.0 < extreme["risk_probability"] < 1.0


def test_a_risky_order_scores_higher_than_a_safe_one():
    safe = fraud_service.assess({
        "order_value": 799, "avg_item_price": 799, "item_count": 1, "hour_of_day": 14,
        "day_of_week": 2, "seller_prior_orders": 1200, "seller_prior_failure_rate": 0.004,
        "category_prior_failure_rate": 0.01, "category_mean_price": 750,
        "buyer_prior_orders": 40,
    })
    risky = fraud_service.assess({
        "order_value": 250000, "avg_item_price": 250000, "item_count": 1, "hour_of_day": 3,
        "day_of_week": 6, "seller_prior_orders": 0, "seller_prior_failure_rate": 0.9,
        "category_prior_failure_rate": 0.4, "category_mean_price": 400,
        "buyer_prior_orders": 0,
    })
    assert risky["risk_probability"] > safe["risk_probability"]


def test_a_brand_new_buyers_first_normal_order_is_not_held():
    """Cold start must not lock out every new customer."""
    result = fraud_service.assess({
        "order_value": 2499, "avg_item_price": 2499, "item_count": 1, "hour_of_day": 15,
        "seller_prior_orders": 800, "seller_prior_failure_rate": 0.01,
        "category_prior_failure_rate": 0.02, "category_mean_price": 2200,
        "buyer_prior_orders": 0,
    })
    assert result["risk_level"] != "HIGH", (
        f"a legitimate first-time buyer was held at p={result['risk_probability']}"
    )


def test_held_orders_carry_human_readable_reasons():
    result = fraud_service.assess({
        "order_value": 250000, "avg_item_price": 250000, "item_count": 40,
        "seller_prior_orders": 0, "seller_prior_failure_rate": 0.9,
        "category_prior_failure_rate": 0.5, "category_mean_price": 100,
        "buyer_prior_orders": 0,
    })
    assert result["reasons"], "a held order must explain itself"
    assert all(isinstance(r, str) and len(r) > 8 for r in result["reasons"])


def test_decision_agrees_with_the_risk_band():
    expected = {"HIGH": "HOLD", "MEDIUM": "REVIEW", "LOW": "ALLOW"}
    for raw in ({"order_value": 100, "avg_item_price": 100},
                {"order_value": 999999, "avg_item_price": 999999, "item_count": 300,
                 "seller_prior_orders": 0, "seller_prior_failure_rate": 1.0}):
        result = fraud_service.assess(raw)
        assert result["decision"] == expected[result["risk_level"]]


def test_risk_api_requires_authentication(client):
    """The scoring endpoint is an evasion oracle if left open: an attacker
    could probe it until they found a vector that scores under the threshold."""
    payload = {"order_value": 4999, "avg_item_price": 4999}
    assert client.post("/api/fraud/predict", json=payload).status_code == 401
    assert client.get("/api/fraud/model-info").status_code == 401


def test_risk_thresholds_are_admin_only(client, buyer_token, admin_token):
    as_buyer = client.get("/api/fraud/model-info", headers=auth(buyer_token)).json()
    assert as_buyer["high_risk_threshold"] is None
    assert as_buyer["features"] is None

    as_admin = client.get("/api/fraud/model-info", headers=auth(admin_token)).json()
    assert as_admin["high_risk_threshold"] is not None
    assert isinstance(as_admin["features"], list)


def test_risk_api_matches_the_service(client, buyer_token):
    payload = {
        "order_value": 4999, "avg_item_price": 4999, "item_count": 1, "hour_of_day": 11,
        "day_of_week": 3, "seller_prior_orders": 300, "seller_prior_failure_rate": 0.02,
        "category_prior_failure_rate": 0.02, "category_mean_price": 4000,
        "buyer_prior_orders": 10,
    }
    api_result = client.post("/api/fraud/predict", json=payload, headers=auth(buyer_token)).json()
    direct = fraud_service.assess(payload)
    assert api_result["risk_probability"] == pytest.approx(direct["risk_probability"], abs=1e-6)


def test_risk_api_validates_its_input(client, buyer_token):
    assert client.post("/api/fraud/predict", json={"order_value": -5, "avg_item_price": 10},
                       headers=auth(buyer_token)).status_code == 422
    assert client.post("/api/fraud/predict",
                       json={"order_value": 10, "avg_item_price": 10, "hour_of_day": 99},
                       headers=auth(buyer_token)).status_code == 422


# ========================================================= recommendations
def _engine():
    from engine import Interaction, ProductRecord, RecommendationEngine

    products = [
        ProductRecord(id=1, name="Wireless Earbuds", category="Electronics",
                      description="bluetooth audio earbuds", price=2000, rating=4.5,
                      rating_count=100, stock=20, seller_id=1, seller_trust=80),
        ProductRecord(id=2, name="Bluetooth Speaker", category="Electronics",
                      description="portable bluetooth audio speaker", price=2500, rating=4.3,
                      rating_count=80, stock=15, seller_id=1, seller_trust=80),
        ProductRecord(id=3, name="Cotton Shirt", category="Fashion",
                      description="formal cotton shirt", price=1200, rating=4.0,
                      rating_count=50, stock=40, seller_id=2, seller_trust=60),
        ProductRecord(id=4, name="Denim Jeans", category="Fashion",
                      description="slim fit denim jeans", price=1800, rating=4.1,
                      rating_count=70, stock=25, seller_id=2, seller_trust=60),
        ProductRecord(id=5, name="Yoga Mat", category="Sports & Fitness",
                      description="non slip yoga mat", price=900, rating=4.6,
                      rating_count=200, stock=60, seller_id=3, seller_trust=95),
    ]
    interactions = [
        Interaction(1, 1, "PURCHASE"), Interaction(1, 2, "VIEW"), Interaction(1, 1, "CLICK"),
        Interaction(2, 3, "PURCHASE"), Interaction(2, 4, "CLICK"), Interaction(2, 3, "VIEW"),
        Interaction(3, 5, "VIEW"),
    ]
    return RecommendationEngine(products, interactions)


def test_content_based_recommendations_follow_the_buyers_category():
    engine = _engine()
    top = engine.recommend(buyer_id=1, top_n=3)
    assert top, "engine returned nothing"
    assert top[0].product.category == "Electronics", (
        f"buyer 1 only engaged with Electronics but got {top[0].product.category}"
    )


def test_a_cold_start_buyer_still_gets_recommendations():
    engine = _engine()
    top = engine.recommend(buyer_id=9999, top_n=3)
    assert len(top) == 3
    assert all(item.reason for item in top)


def test_purchased_items_are_not_recommended_again():
    engine = _engine()
    ids = [item.product.id for item in engine.recommend(buyer_id=1, top_n=5)]
    assert 1 not in ids, "an already-purchased product should not be re-recommended"


def test_scores_are_bounded_and_ordered():
    engine = _engine()
    results = engine.recommend(buyer_id=2, top_n=5)
    scores = [r.matching_score for r in results]
    assert scores == sorted(scores, reverse=True), "results must be ranked"
    assert all(0 <= s <= 1 for s in scores)


def test_matching_score_rewards_trust_and_punishes_fraud():
    from engine import ProductRecord

    engine = _engine()
    trusted = ProductRecord(id=90, name="X", category="Electronics", description="x",
                            price=2000, rating=4.5, rating_count=10, stock=50,
                            seller_id=1, seller_trust=95, seller_fraud_flags=0)
    risky = ProductRecord(id=91, name="X", category="Electronics", description="x",
                          price=2000, rating=4.5, rating_count=10, stock=50,
                          seller_id=2, seller_trust=20, seller_fraud_flags=3)
    good, _ = engine.matching_score(trusted, 0.5, 2000)
    bad, _ = engine.matching_score(risky, 0.5, 2000)
    assert good > bad


def test_out_of_stock_products_are_excluded():
    from engine import Interaction, ProductRecord, RecommendationEngine

    engine = RecommendationEngine(
        [ProductRecord(id=1, name="Gone", category="Electronics", description="x",
                       price=100, rating=4, rating_count=1, stock=0, seller_id=1)],
        [Interaction(1, 1, "VIEW")],
    )
    assert engine.recommend(buyer_id=1) == []


def test_empty_catalog_is_handled():
    from engine import RecommendationEngine

    engine = RecommendationEngine([], [])
    assert engine.recommend(buyer_id=1) == []
    assert engine.popular() == []


def test_similar_products_are_content_neighbours():
    engine = _engine()
    similar = engine.similar_products(1, top_n=2)
    assert similar
    assert similar[0].product.category == "Electronics"


def test_popularity_baseline_is_deterministic():
    engine = _engine()
    assert [s.product.id for s in engine.popular(3)] == [s.product.id for s in engine.popular(3)]


# ====================================================== dispute decisions
def test_dispute_decision_weights_sum_to_one():
    from app.services.dispute_service import WEIGHTS

    assert abs(sum(WEIGHTS.values()) - 1.0) < 1e-9


def test_evidence_quality_rewards_specificity():
    from app.services.dispute_service import _evidence_quality

    assert _evidence_quality("") == 0.0
    vague = _evidence_quality("it did not arrive")
    detailed = _evidence_quality(
        "The courier tracking shows delivered on 3 May but nothing arrived. "
        "I have the tracking screenshot, the invoice and an email from the courier "
        "confirming they could not provide photo proof of delivery."
    )
    assert detailed > vague


def test_dispute_thresholds_leave_an_escalation_band():
    from app.services.dispute_service import REFUND_THRESHOLD, RELEASE_THRESHOLD

    assert RELEASE_THRESHOLD < 0 < REFUND_THRESHOLD, "there must be an uncertainty band"


# --------------------------------------------------------------------------
# Recommendation A/B assignment.
#
# The sheet asks for a CTR improvement. A click-through rate is a comparison,
# so a slice of buyers is served the popularity baseline and both arms record
# impressions. These pin down the properties that make the comparison valid.
# --------------------------------------------------------------------------

def test_arm_assignment_is_stable_for_a_buyer():
    """A buyer who flipped arms between visits would void the comparison."""
    from app.services import recommendation_service as rec

    for buyer_id in range(1, 60):
        first = rec.assign_arm(buyer_id)
        assert first in (rec.HYBRID_ARM, rec.BASELINE_ARM)
        assert all(rec.assign_arm(buyer_id) == first for _ in range(5))


def test_both_arms_actually_get_traffic():
    """A split that never serves the control arm measures nothing."""
    from app.services import recommendation_service as rec

    arms = [rec.assign_arm(i) for i in range(1, 401)]
    baseline = arms.count(rec.BASELINE_ARM)
    assert 0 < baseline < len(arms), "one arm received no buyers at all"
    # a 50/50 split should land near half; this is wide enough not to flake
    assert 0.30 < baseline / len(arms) < 0.70


def test_the_experiment_can_be_switched_off(monkeypatch):
    """Setting the split to zero must serve everyone the hybrid engine."""
    from app.config import settings
    from app.services import recommendation_service as rec

    monkeypatch.setattr(settings, "RECOMMENDATION_AB_SPLIT", 0.0, raising=False)
    assert all(rec.assign_arm(i) == rec.HYBRID_ARM for i in range(1, 50))


def test_the_control_arm_logs_impressions():
    """Without a denominator the baseline's CTR is undefined, not zero."""
    import inspect
    from app.services import recommendation_service as rec

    source = inspect.getsource(rec.baseline_for_user)
    assert "RecommendationEvent(" in source
    assert "log_impressions" in source, (
        "the control arm must record impressions, or its CTR has no denominator"
    )
