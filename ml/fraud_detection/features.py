"""Shared feature contract for the order-risk model.

WHAT CHANGED, AND WHY
=====================
This module used to define the feature contract for a model trained on 60,000
transactions that this project generated itself, with a hand-written rule
deciding which of them were fraud. A model trained that way learns the rule it
was given. Its accuracy describes the generator, not fraud, so both the
generator and that model have been removed.

What replaces them is a model trained on REAL order outcomes from the Olist
Brazilian E-Commerce dataset (CC BY-NC-SA 4.0): the label is whether an order
actually failed to complete - status `canceled` or `unavailable` - which is a
fact recorded in the source file rather than a judgement this project invented.

The two AI models in this project are now clearly different things:

  FRAUD DETECTION   ml/fraud_detection/train_creditcard.py
                    Real labelled fraud (ULB / Worldline). Reports the
                    project's fraud-detection result.

  ORDER RISK        ml/fraud_detection/train_order_risk.py
                    Real order outcomes (Olist). Screens live orders in this
                    marketplace before payment is taken.

An order-risk score is NOT a fraud probability, and nothing in the system calls
it one.

THE FEATURE SET, AND WHY IT IS SMALL
------------------------------------
Every feature below is computable from two places: the Olist file at the moment
an order was placed, and this marketplace at the moment an order is placed. A
feature available in only one of them would train fine and then be a constant
at serving time, which silently shifts the input distribution the model sees.
So the contract is the intersection, and it is deliberately short.

Anything that could only be known AFTER the order - the delivery date, the
review, the final status - is excluded, because including it would leak the
answer into the features.
"""
from __future__ import annotations

import math

FEATURE_ORDER: list[str] = [
    "order_value",
    "log_order_value",
    "item_count",
    "avg_item_price",
    "hour_of_day",
    "day_of_week",
    "is_night",
    "is_weekend",
    "seller_prior_orders",
    "seller_prior_failure_rate",
    "seller_is_new",
    "category_prior_failure_rate",
    "price_vs_category_mean",
    "buyer_prior_orders",
    "buyer_is_new",
]

# Shown to a person next to a risk score, so a held order is never an
# unexplained decision. These describe the signal, not the model's internals.
FEATURE_EXPLANATIONS: dict[str, str] = {
    "seller_prior_failure_rate": "This seller has a higher-than-usual rate of orders that did not complete",
    "seller_is_new": "This seller has very little order history to judge from",
    "category_prior_failure_rate": "Orders in this category fail more often than average",
    "order_value": "Order value is unusually high",
    "price_vs_category_mean": "Item is priced far from the norm for its category",
    "buyer_is_new": "Buyer account has no order history yet",
    "is_night": "Order placed during low-activity night hours",
    "item_count": "Unusually large number of units in one order",
}

# Smoothing for the two rate features. A seller with one prior order and one
# failure is not a 100%-failure seller; the prior pulls small samples toward
# the base rate until there is enough history to move them.
RATE_PRIOR_STRENGTH = 20.0

# Replaced at load time by the value measured on the training period. The
# constant here is only a fallback for a model bundle that predates the field.
DEFAULT_BASE_FAILURE_RATE = 0.0125

NEW_SELLER_ORDER_THRESHOLD = 5


def smoothed_rate(failures: float, total: float, base_rate: float,
                  strength: float = RATE_PRIOR_STRENGTH) -> float:
    """Bayesian-damped failure rate: (failures + prior) / (total + strength)."""
    return (float(failures) + base_rate * strength) / (float(total) + strength)


def derive_features(raw: dict) -> dict:
    """Expand raw order attributes into the full feature vector.

    Every derived column is a deterministic function of the raw values, so the
    training script and the live service compute them identically.
    """
    order_value = float(raw.get("order_value", 0.0))
    item_count = int(raw.get("item_count", 1) or 1)
    avg_item_price = float(raw.get("avg_item_price", order_value / max(1, item_count)))
    hour = int(raw.get("hour_of_day", 12))
    weekday = int(raw.get("day_of_week", 2))

    seller_prior = float(raw.get("seller_prior_orders", 0))
    buyer_prior = float(raw.get("buyer_prior_orders", 0))
    category_mean = float(raw.get("category_mean_price", 0.0))

    return {
        "order_value": order_value,
        "log_order_value": math.log1p(max(0.0, order_value)),
        "item_count": item_count,
        "avg_item_price": avg_item_price,
        "hour_of_day": hour,
        "day_of_week": weekday,
        "is_night": 1 if (hour < 6 or hour >= 22) else 0,
        "is_weekend": 1 if weekday >= 5 else 0,
        "seller_prior_orders": seller_prior,
        "seller_prior_failure_rate": float(raw.get("seller_prior_failure_rate", 0.0)),
        "seller_is_new": 1 if seller_prior < NEW_SELLER_ORDER_THRESHOLD else 0,
        "category_prior_failure_rate": float(raw.get("category_prior_failure_rate", 0.0)),
        # 1.0 means "priced exactly at the category norm". Guarded so an unseen
        # category cannot divide by zero.
        "price_vs_category_mean": (
            avg_item_price / category_mean if category_mean > 0 else 1.0
        ),
        "buyer_prior_orders": buyer_prior,
        "buyer_is_new": 1 if buyer_prior < 1 else 0,
    }


def to_vector(raw: dict) -> list[float]:
    """Feature vector in the exact order the model was trained on."""
    features = derive_features(raw)
    return [float(features[name]) for name in FEATURE_ORDER]


def top_reasons(raw: dict, limit: int = 3, *,
                base_rate: float = DEFAULT_BASE_FAILURE_RATE) -> list[str]:
    """Plain-language account of what made an order look risky.

    These explain the signals present in the feature vector. The probability
    itself always comes from the model, never from these rules.
    """
    f = derive_features(raw)
    hits: list[tuple[float, str]] = []

    if f["seller_prior_failure_rate"] > base_rate * 2:
        hits.append((5.0, FEATURE_EXPLANATIONS["seller_prior_failure_rate"]))
    if f["seller_is_new"]:
        hits.append((3.0, FEATURE_EXPLANATIONS["seller_is_new"]))
    if f["category_prior_failure_rate"] > base_rate * 1.5:
        hits.append((2.5, FEATURE_EXPLANATIONS["category_prior_failure_rate"]))
    if f["price_vs_category_mean"] >= 3 or f["price_vs_category_mean"] <= 0.2:
        hits.append((2.2, FEATURE_EXPLANATIONS["price_vs_category_mean"]))
    if f["buyer_is_new"]:
        hits.append((2.0, FEATURE_EXPLANATIONS["buyer_is_new"]))
    if f["item_count"] >= 10:
        hits.append((1.8, FEATURE_EXPLANATIONS["item_count"]))
    if f["is_night"]:
        hits.append((1.0, FEATURE_EXPLANATIONS["is_night"]))

    hits.sort(key=lambda h: h[0], reverse=True)
    return [text for _, text in hits[:limit]]
