"""Order-risk model, trained on real order outcomes.

WHAT IS BEING PREDICTED
=======================
Given what is known when an order is placed, how likely is it that the order
will NOT complete?

The label comes from the Olist Brazilian E-Commerce dataset (CC BY-NC-SA 4.0):
an order is a failure when its recorded final `order_status` is anything other
than `delivered`. That is a fact in the source file. Nothing about the label is
inferred, assigned or invented by this project.

Two things make that label honest rather than convenient:

  * RIGHT CENSORING. An order placed three days before the file ends may be
    "shipped" simply because it has not arrived yet. Those are not failures,
    they are unfinished. Only orders with at least 60 days of observation after
    purchase are used, so every order in the sample had time to complete.

  * ORDERS WITH NO LINE ITEMS ARE DROPPED, and that removes a real failure
    mode. 609 orders are marked `unavailable` and 603 of them have no rows in
    the order-items file at all - no price, no product, no seller. None of the
    features exist for them, so they cannot be scored, and pretending otherwise
    would mean inventing their contents. The count is reported with the
    results so the gap is visible rather than quietly absorbed.

WHY THIS IS NOT CALLED FRAUD
----------------------------
A cancelled order is not necessarily fraud. It may be a seller who ran out of
stock, a buyer who changed their mind, or a payment that never cleared. Olist
publishes no fraud flag, so this project does not claim to have one. The model
is named for what it predicts: order risk. The separate fraud-detection result
in this project comes from a dataset that does carry real fraud labels
(ml/fraud_detection/train_creditcard.py) and is reported separately.

HOW LEAKAGE IS PREVENTED
------------------------
Two things could leak the answer into the features, and both are handled:

  1. Post-hoc columns. Delivery dates, review scores and the status itself are
     not known when an order is placed, so none of them is a feature.

  2. Aggregates computed over the whole file. A seller's failure rate computed
     from all their orders includes the order being predicted. Instead every
     history feature is built by walking the orders in time order and using
     only what had already happened - an expanding window. The first order a
     seller ever takes sees a seller history of zero, exactly as it would in
     production.

The split is by TIME, not at random: the model trains on the earlier part of
the timeline and is tested on the later part, so it is never scored on a period
it learned from.

Run:  python ml/fraud_detection/train_order_risk.py
"""
from __future__ import annotations

import argparse
import csv
import json
import statistics
import sys
from collections import defaultdict
from datetime import datetime, timedelta
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[2]
BACKEND = ROOT / "backend"
sys.path.insert(0, str(BACKEND))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from features import (  # noqa: E402
    FEATURE_ORDER,
    NEW_SELLER_ORDER_THRESHOLD,
    RATE_PRIOR_STRENGTH,
    derive_features,
    smoothed_rate,
)

MODELS_DIR = ROOT / "ml" / "models"
REPORTS_DIR = ROOT / "ml" / "reports"
BUNDLE_PATH = MODELS_DIR / "order_risk_model.joblib"
REPORT_PATH = REPORTS_DIR / "order_risk_metrics.json"

DELIVERED = "delivered"
OBSERVATION_DAYS = 60      # right-censoring guard, see the module docstring
TRAIN_FRACTION = 0.80
RANDOM_STATE = 42

csv.field_size_limit(10_000_000)


# --------------------------------------------------------------------------- #
# Source data
# --------------------------------------------------------------------------- #
def _read(source_key: str) -> tuple[list[dict], Path]:
    from data_ingestion.common import ALL_SOURCES, download, validate_columns

    source = ALL_SOURCES[source_key]
    path = download(source)
    validate_columns(path, source)
    with path.open(newline="", encoding="utf-8-sig", errors="replace") as fh:
        return list(csv.DictReader(fh)), path


def _parse(ts: str | None) -> datetime | None:
    ts = (ts or "").strip()
    if not ts:
        return None
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d"):
        try:
            return datetime.strptime(ts, fmt)
        except ValueError:
            continue
    return None


def build_dataset() -> tuple[list[dict], list[int], list[datetime], dict]:
    """One row per order, in time order, with expanding-window history features."""
    print("Reading the source files ...")
    orders, _ = _read("olist_orders")
    items, _ = _read("olist_order_items")
    products, _ = _read("olist_products")
    customers, _ = _read("olist_customers")
    categories, _ = _read("olist_category_translation")

    english = {
        r["product_category_name"]: r["product_category_name_english"]
        for r in categories if r.get("product_category_name")
    }
    category_of = {
        r["product_id"]: english.get(
            (r.get("product_category_name") or "").strip(),
            (r.get("product_category_name") or "uncategorised").strip() or "uncategorised",
        )
        for r in products
    }
    # customer_id is unique per order in this dataset; customer_unique_id is the
    # person. Without this join every buyer would look like a first-time buyer.
    person_of = {r["customer_id"]: r["customer_unique_id"] for r in customers}

    # ---- roll the line items up to orders -------------------------------- #
    by_order: dict[str, dict] = defaultdict(
        lambda: {"value": 0.0, "items": 0, "sellers": set(), "categories": []}
    )
    for row in items:
        try:
            price = float(row.get("price") or 0)
        except ValueError:
            continue
        bucket = by_order[row["order_id"]]
        bucket["value"] += price
        bucket["items"] += 1
        bucket["sellers"].add(row.get("seller_id"))
        bucket["categories"].append(category_of.get(row.get("product_id"), "uncategorised"))

    # ---- assemble orders, dropping what cannot be used ------------------- #
    # The last purchase in the file. Orders newer than OBSERVATION_DAYS before
    # this are still in flight and are excluded rather than counted as failures.
    latest = max(
        (d for d in (_parse(r.get("order_purchase_timestamp")) for r in orders) if d),
        default=None,
    )
    horizon = latest - timedelta(days=OBSERVATION_DAYS) if latest else None

    assembled = []
    dropped = defaultdict(int)
    for row in orders:
        order_id = row["order_id"]
        bucket = by_order.get(order_id)
        purchased = _parse(row.get("order_purchase_timestamp"))
        status = (row.get("order_status") or "").strip().lower()

        if purchased is None:
            dropped["no_purchase_timestamp"] += 1
            continue
        if not bucket or bucket["items"] == 0:
            # An order with no line items. Most of these are the `unavailable`
            # ones, so dropping them silently would remove a large part of the
            # positive class; they are counted and reported instead.
            dropped["no_line_items"] += 1
            continue
        if not status:
            dropped["no_status"] += 1
            continue
        if horizon and purchased > horizon:
            dropped["still_in_observation_window"] += 1
            continue

        seller_id = sorted(s for s in bucket["sellers"] if s)[:1]
        assembled.append({
            "order_id": order_id,
            "timestamp": purchased,
            "value": bucket["value"],
            "items": bucket["items"],
            "category": max(set(bucket["categories"]), key=bucket["categories"].count),
            "seller_id": seller_id[0] if seller_id else "unknown",
            "person_id": person_of.get(row.get("customer_id"), row.get("customer_id")),
            "failed": 0 if status == DELIVERED else 1,
        })

    assembled.sort(key=lambda r: r["timestamp"])
    print(f"  orders usable                   {len(assembled):,}")
    print(f"  rows dropped                    {dict(dropped)}")

    base_rate = sum(r["failed"] for r in assembled) / len(assembled)
    print(f"  base failure rate               {base_rate:.4%}")

    # ---- expanding-window history ---------------------------------------- #
    print("Building history features in time order (no future information) ...")
    seller_total: dict[str, int] = defaultdict(int)
    seller_failed: dict[str, int] = defaultdict(int)
    category_total: dict[str, int] = defaultdict(int)
    category_failed: dict[str, int] = defaultdict(int)
    category_price_sum: dict[str, float] = defaultdict(float)
    category_price_n: dict[str, int] = defaultdict(int)
    person_total: dict[str, int] = defaultdict(int)

    rows, labels, stamps = [], [], []
    for record in assembled:
        seller = record["seller_id"]
        category = record["category"]
        person = record["person_id"]
        avg_item_price = record["value"] / max(1, record["items"])
        seen = category_price_n[category]

        raw = {
            "order_value": record["value"],
            "item_count": record["items"],
            "avg_item_price": avg_item_price,
            "hour_of_day": record["timestamp"].hour,
            "day_of_week": record["timestamp"].weekday(),
            "seller_prior_orders": seller_total[seller],
            "seller_prior_failure_rate": smoothed_rate(
                seller_failed[seller], seller_total[seller], base_rate
            ),
            "category_prior_failure_rate": smoothed_rate(
                category_failed[category], category_total[category], base_rate
            ),
            "category_mean_price": (
                category_price_sum[category] / seen if seen else 0.0
            ),
            "buyer_prior_orders": person_total[person],
        }
        rows.append(derive_features(raw))
        labels.append(record["failed"])
        stamps.append(record["timestamp"])

        # only now does this order become history
        seller_total[seller] += 1
        category_total[category] += 1
        person_total[person] += 1
        category_price_sum[category] += avg_item_price
        category_price_n[category] += 1
        if record["failed"]:
            seller_failed[seller] += 1
            category_failed[category] += 1

    # Category priors as they stand at the end of the training period, saved so
    # the live service can look up a category it recognises.
    meta = {
        "base_failure_rate": base_rate,
        "rows_dropped": dict(dropped),
        "orders_usable": len(assembled),
        "category_rates": {
            c: round(smoothed_rate(category_failed[c], category_total[c], base_rate), 6)
            for c in category_total
        },
        "category_mean_price": {
            c: round(category_price_sum[c] / category_price_n[c], 2)
            for c in category_price_n if category_price_n[c]
        },
    }
    return rows, labels, stamps, meta


# --------------------------------------------------------------------------- #
# Training
# --------------------------------------------------------------------------- #
def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--no-save", action="store_true", help="evaluate without writing the model")
    args = parser.parse_args()

    import pandas as pd
    from sklearn.calibration import CalibratedClassifierCV
    from sklearn.ensemble import RandomForestClassifier
    from sklearn.linear_model import LogisticRegression
    from sklearn.metrics import (
        average_precision_score,
        brier_score_loss,
        confusion_matrix,
        f1_score,
        precision_score,
        recall_score,
        roc_auc_score,
    )
    from sklearn.pipeline import Pipeline
    from sklearn.preprocessing import StandardScaler

    print("=" * 78)
    print("  ORDER-RISK MODEL - real order outcomes, Olist (CC BY-NC-SA 4.0)")
    print("=" * 78)

    rows, labels, stamps, meta = build_dataset()
    frame = pd.DataFrame(rows, columns=FEATURE_ORDER)
    y = np.asarray(labels)

    # ---- temporal split --------------------------------------------------- #
    cut = int(len(frame) * TRAIN_FRACTION)
    cutoff = stamps[cut]
    X_train, X_test = frame.iloc[:cut], frame.iloc[cut:]
    y_train, y_test = y[:cut], y[cut:]
    print(f"\n  temporal cutoff                 {cutoff:%Y-%m-%d}")
    print(f"  train rows                      {len(X_train):,}  "
          f"({y_train.sum():,} failures, {y_train.mean():.3%})")
    print(f"  test rows                       {len(X_test):,}  "
          f"({y_test.sum():,} failures, {y_test.mean():.3%})")

    if y_test.sum() < 20:
        raise SystemExit("Too few failures in the test period to evaluate honestly.")

    majority_accuracy = 1 - y_test.mean()
    print(f"  majority-class accuracy         {majority_accuracy:.4%}  "
          "<- what 'predict nothing fails' scores")

    candidates: dict[str, Pipeline] = {
        "LogisticRegression": Pipeline([
            ("scale", StandardScaler()),
            ("clf", LogisticRegression(max_iter=2000, class_weight="balanced",
                                       random_state=RANDOM_STATE)),
        ]),
        "RandomForest": Pipeline([
            ("clf", RandomForestClassifier(
                n_estimators=300, min_samples_leaf=5, class_weight="balanced_subsample",
                n_jobs=-1, random_state=RANDOM_STATE)),
        ]),
    }
    try:
        from xgboost import XGBClassifier

        positive = max(1, int(y_train.sum()))
        candidates["XGBoost"] = Pipeline([
            ("clf", XGBClassifier(
                n_estimators=400, max_depth=5, learning_rate=0.06,
                subsample=0.9, colsample_bytree=0.9, eval_metric="aucpr",
                scale_pos_weight=(len(y_train) - positive) / positive,
                random_state=RANDOM_STATE, n_jobs=-1, tree_method="hist")),
        ])
    except ImportError:
        print("  (xgboost not installed - skipping that candidate)")

    results = []
    fitted: dict[str, Pipeline] = {}
    for name, pipeline in candidates.items():
        print(f"\n  Training {name} ...")
        pipeline.fit(X_train, y_train)
        probability = pipeline.predict_proba(X_test)[:, 1]
        predicted = (probability >= 0.5).astype(int)
        tn, fp, fn, tp = confusion_matrix(y_test, predicted).ravel()
        entry = {
            "model": name,
            "accuracy": float((predicted == y_test).mean()),
            "precision": float(precision_score(y_test, predicted, zero_division=0)),
            "recall": float(recall_score(y_test, predicted, zero_division=0)),
            "f1": float(f1_score(y_test, predicted, zero_division=0)),
            "roc_auc": float(roc_auc_score(y_test, probability)),
            "pr_auc": float(average_precision_score(y_test, probability)),
            "brier": float(brier_score_loss(y_test, probability)),
            "confusion_matrix": {"true_negative": int(tn), "false_positive": int(fp),
                                 "false_negative": int(fn), "true_positive": int(tp)},
        }
        results.append(entry)
        fitted[name] = pipeline
        print(f"    PR-AUC {entry['pr_auc']:.4f}   ROC-AUC {entry['roc_auc']:.4f}   "
              f"recall {entry['recall']:.3f}   precision {entry['precision']:.3f}")

    # ---- model selection -------------------------------------------------- #
    # PR-AUC decides, not accuracy: at a 2.2% base rate accuracy is dominated by
    # the negative class and a model that predicts nothing scores 98.5%.
    #
    # But the three candidates land within a hundredth of each other on PR-AUC,
    # and with 293 failures in the test period that gap is well inside the noise.
    # Picking the top of a noisy ranking is how a project ends up reporting a
    # model that only won its sample. So the gap is measured: PR-AUC is
    # bootstrapped over the test set, every model within one standard error of
    # the best is treated as tied, and among those the one with the better
    # ranking behaviour (ROC-AUC) is chosen, breaking any remaining tie toward
    # the simpler model.
    rng = np.random.default_rng(RANDOM_STATE)
    probabilities = {name: pipe.predict_proba(X_test)[:, 1] for name, pipe in fitted.items()}
    boot: dict[str, list[float]] = {name: [] for name in fitted}
    for _ in range(300):
        idx = rng.integers(0, len(y_test), len(y_test))
        if y_test[idx].sum() == 0:
            continue
        for name, probability in probabilities.items():
            boot[name].append(float(average_precision_score(y_test[idx], probability[idx])))
    std_error = {name: float(np.std(values)) for name, values in boot.items()}

    ranked = sorted(results, key=lambda r: -r["pr_auc"])
    leader = ranked[0]
    tolerance = std_error.get(leader["model"], 0.0)
    tied = [r for r in results if r["pr_auc"] >= leader["pr_auc"] - tolerance]

    # ---- serving-usability gate ----------------------------------------- #
    # PR-AUC is an aggregate ranking measure over the whole test set. It can
    # be satisfied by a model whose probability surface is flat at zero across
    # most of the input space: it orders the handful of rows it does score,
    # and the rest tie at 0. That model looks fine in the table above and is
    # useless as a gate, because at serving time a clearly risky order and a
    # clearly safe one both come back 0.00 and the band is decided by a coin.
    #
    # This was not hypothetical. An earlier run selected a Random Forest on
    # PR-AUC that returned exactly 0.0 for both probes below, and the backend
    # test test_a_risky_order_scores_higher_than_a_safe_one failed. So the
    # ranking measure is no longer trusted on its own: a model must also
    # produce a graded score, checked on data it did not train on.
    def _probe_pair():
        """A safe and a risky order, built from the training data's own stats."""
        median = X_train.median()
        safe, risky = median.copy(), median.copy()

        def q(column, percentile):
            return float(X_train[column].quantile(percentile)) if column in X_train else 0.0

        safe["seller_prior_orders"] = q("seller_prior_orders", 0.90)
        safe["seller_prior_failure_rate"] = 0.0
        safe["seller_is_new"] = 0.0
        safe["category_prior_failure_rate"] = 0.0
        safe["buyer_is_new"] = 0.0
        safe["buyer_prior_orders"] = q("buyer_prior_orders", 0.90)
        safe["price_vs_category_mean"] = 1.0
        safe["is_night"] = 0.0
        safe["is_weekend"] = 0.0

        risky["seller_prior_orders"] = 0.0
        risky["seller_prior_failure_rate"] = q("seller_prior_failure_rate", 0.99)
        risky["seller_is_new"] = 1.0
        risky["category_prior_failure_rate"] = q("category_prior_failure_rate", 0.99)
        risky["buyer_is_new"] = 1.0
        risky["buyer_prior_orders"] = 0.0
        risky["price_vs_category_mean"] = q("price_vs_category_mean", 0.99)
        risky["is_night"] = 1.0
        risky["is_weekend"] = 1.0
        return (safe.to_frame().T[FEATURE_ORDER].astype(float),
                risky.to_frame().T[FEATURE_ORDER].astype(float))

    safe_probe, risky_probe = _probe_pair()
    serving = {}
    for name, pipe in fitted.items():
        probability = probabilities[name]
        p_safe = float(pipe.predict_proba(safe_probe)[0, 1])
        p_risky = float(pipe.predict_proba(risky_probe)[0, 1])
        nonzero = float((probability > 0).mean())
        distinct = int(len(np.unique(np.round(probability, 6))))
        serving[name] = {
            "share_of_test_orders_scored_above_zero": round(nonzero, 4),
            "distinct_scores_emitted": distinct,
            "probe_safe": round(p_safe, 8),
            "probe_risky": round(p_risky, 8),
            "separates_the_probes": p_risky > p_safe,
            "usable_as_a_gate": bool(p_risky > p_safe and nonzero >= 0.50 and distinct >= 20),
        }

    print("\n  Serving usability (a flat score cannot gate anything):")
    for name, s in serving.items():
        verdict = "usable" if s["usable_as_a_gate"] else "NOT USABLE"
        print(f"    {name:20} scored>0 {s['share_of_test_orders_scored_above_zero']:6.1%}  "
              f"distinct {s['distinct_scores_emitted']:5}  "
              f"probe {s['probe_safe']:.5f} -> {s['probe_risky']:.5f}   {verdict}")

    usable = [r for r in tied if serving[r["model"]]["usable_as_a_gate"]]
    rejected = [r["model"] for r in tied if not serving[r["model"]]["usable_as_a_gate"]]
    if usable:
        pool = usable
    else:
        pool = [r for r in results if serving[r["model"]]["usable_as_a_gate"]] or tied
        print("  No tied model is usable as a gate; widening the pool.")

    simplicity = {"LogisticRegression": 0, "RandomForest": 1, "XGBoost": 2}
    best = min(pool, key=lambda r: (-r["roc_auc"], simplicity.get(r["model"], 9)))

    print(f"\n  PR-AUC bootstrap standard error: "
          + ", ".join(f"{n} ±{e:.4f}" for n, e in std_error.items()))
    print(f"  Statistically tied: {[r['model'] for r in tied]}")
    if rejected:
        print(f"  Rejected as unservable: {rejected}")
    print(f"  Selected: {best['model']}  "
          f"(PR-AUC {best['pr_auc']:.4f}, ROC-AUC {best['roc_auc']:.4f})")
    selection = {
        "rule": (
            "highest PR-AUC, then every model within one bootstrap standard error of it "
            "treated as tied, then only those usable as a gate (graded score, probes "
            "strictly ordered), then the best ROC-AUC among those, then the simpler model"
        ),
        "bootstrap_resamples": 300,
        "pr_auc_standard_error": {n: round(e, 5) for n, e in std_error.items()},
        "statistically_tied": [r["model"] for r in tied],
        "serving_usability": serving,
        "rejected_as_unservable": rejected,
        "selected": best["model"],
    }

    # ---- calibration ------------------------------------------------------ #
    # A risk score is only useful if "8%" means roughly eight in a hundred, so
    # the winner is calibrated on a held-out slice of the TRAINING period.
    calibration_cut = int(len(X_train) * 0.85)
    try:
        from sklearn.frozen import FrozenEstimator

        estimator = FrozenEstimator(fitted[best["model"]])
    except ImportError:  # scikit-learn < 1.6
        estimator = fitted[best["model"]]
    calibrated = CalibratedClassifierCV(estimator, method="isotonic", cv="prefit"
                                        if estimator is fitted[best["model"]] else None)
    calibrated.fit(X_train.iloc[calibration_cut:], y_train[calibration_cut:])
    calibrated_probability = calibrated.predict_proba(X_test)[:, 1]
    calibration = {
        "method": "isotonic, fitted on the last 15% of the training period",
        "brier_before": float(brier_score_loss(y_test, fitted[best["model"]].predict_proba(X_test)[:, 1])),
        "brier_after": float(brier_score_loss(y_test, calibrated_probability)),
        "pr_auc_after": float(average_precision_score(y_test, calibrated_probability)),
    }
    print(f"  Brier {calibration['brier_before']:.5f} -> {calibration['brier_after']:.5f}")

    # ---- operating thresholds -------------------------------------------- #
    # Chosen on the training period, never on the test period.
    train_probability = calibrated.predict_proba(X_train)[:, 1]
    base = meta["base_failure_rate"]
    # Quantiles alone are not enough: an isotonic step function maps most of the
    # training period to exactly zero, so the 90th percentile can BE zero, which
    # would put every order in the warning band. Each threshold therefore also
    # has to clear a multiple of the base failure rate, so the bands always mean
    # something - "twice as likely to fail as an average order" and "five times".
    medium = max(float(np.quantile(train_probability, 0.90)), 2 * base)
    high = max(float(np.quantile(train_probability, 0.99)), 5 * base, medium * 1.5)
    held = float((calibrated_probability >= high).mean())
    warned = float((calibrated_probability >= medium).mean())
    print(f"  warn above {medium:.4f} ({warned:.2%} of test orders)")
    print(f"  hold above {high:.4f} ({held:.2%} of test orders)")

    blocked = calibrated_probability >= high
    precision_at_block = float(y_test[blocked].mean()) if blocked.sum() else 0.0
    recall_at_block = float(y_test[blocked].sum() / max(1, y_test.sum()))
    print(f"  of the orders it would hold, {precision_at_block:.1%} did fail "
          f"(catching {recall_at_block:.1%} of all failures)")

    # ---- serving range ---------------------------------------------------- #
    # A tree model asked about a value far outside anything it was trained on
    # does not extrapolate, it returns whatever the nearest leaf says - which
    # can be lower than for an ordinary order. This marketplace carries prices
    # in several currencies and can easily produce an order value ten times
    # anything in a Brazilian dataset from 2017, so the serving code clips each
    # feature to the range the model actually saw. A clipped prediction is an
    # honest "at least this extreme", and the clipping is recorded here.
    clip = {
        name: [float(X_train[name].quantile(0.01)), float(X_train[name].quantile(0.99))]
        for name in FEATURE_ORDER
    }

    importances = {}
    model = fitted[best["model"]].named_steps["clf"]
    if hasattr(model, "feature_importances_"):
        importances = {
            name: round(float(value), 5)
            for name, value in sorted(
                zip(FEATURE_ORDER, model.feature_importances_),
                key=lambda kv: -kv[1],
            )
        }
        print("\n  Most informative features:")
        for name, value in list(importances.items())[:6]:
            print(f"    {name:32s} {value:.4f}")

    report = {
        "model_name": "order-risk",
        "predicts": "probability that an order will not complete (cancelled or unavailable)",
        "IS_NOT": "a fraud probability - the source dataset carries no fraud label",
        "dataset": {
            "name": "Olist Brazilian E-Commerce",
            "licence": "CC BY-NC-SA 4.0 (non-commercial)",
            "url": "https://www.kaggle.com/datasets/olistbr/brazilian-ecommerce",
            "real_data": True,
            "label_definition": (
                "final order_status is not 'delivered', as recorded in the source file, "
                f"for orders with at least {OBSERVATION_DAYS} days of observation after purchase"
            ),
            "censoring": (
                f"orders purchased within {OBSERVATION_DAYS} days of the end of the file are "
                "excluded, because an order still in transit is not a failed order"
            ),
            "orders_usable": meta["orders_usable"],
            "rows_dropped": meta["rows_dropped"],
            "base_failure_rate": round(meta["base_failure_rate"], 6),
        },
        "protocol": {
            "split": "temporal",
            "cutoff": cutoff.isoformat(),
            "train_fraction": TRAIN_FRACTION,
            "train_rows": int(len(X_train)),
            "test_rows": int(len(X_test)),
            "train_failures": int(y_train.sum()),
            "test_failures": int(y_test.sum()),
            "leakage_controls": (
                "History features built with an expanding window in time order, so an "
                "order never sees itself or anything later. No post-order column "
                "(delivery date, review, final status) is a feature. Thresholds and "
                "calibration fitted on the training period only."
            ),
            "random_state": RANDOM_STATE,
        },
        "majority_class_baseline_accuracy": float(majority_accuracy),
        "why_accuracy_is_not_the_headline": (
            f"Predicting that no order ever fails scores {majority_accuracy:.2%} accuracy "
            "on this test period while catching nothing. PR-AUC and recall at the "
            "operating threshold are what the model is judged on."
        ),
        "results": results,
        "selected_model": best["model"],
        "model_selection": selection,
        "calibration": calibration,
        "operating_point": {
            "high_threshold": high,
            "medium_threshold": medium,
            "share_of_orders_held": held,
            "share_of_orders_warned": warned,
            "threshold_rule": (
                "warn at max(90th percentile of training scores, 2x base failure rate); "
                "hold at max(99th percentile, 5x base failure rate, 1.5x the warn level)"
            ),
            "precision_at_high_threshold": precision_at_block,
            "recall_at_high_threshold": recall_at_block,
        },
        "feature_importances": importances,
        "serving_feature_range": {k: [round(v[0], 4), round(v[1], 4)] for k, v in clip.items()},
        "limitations": [
            "An undelivered order is not proof of fraud. It can be a seller out of "
            "stock, a buyer who changed their mind, or a payment that never cleared. "
            "This model measures the risk that an order will not complete, and the "
            "project does not present it as fraud detection.",
            "603 orders marked `unavailable` carry no line items at all and therefore "
            "have none of the features. They are excluded, which removes a real "
            "failure mode from the sample and means recall here is measured against "
            "the failures that could be represented, not against every failure.",
            "The training data is a Brazilian marketplace, 2016-2018. Applying it to "
            "orders in this prototype transfers that marketplace's failure patterns; "
            "a deployment with its own history should retrain on that history.",
            "Only features available in BOTH the source dataset and this application "
            "are used, so signals a real platform would have (device, payment "
            "instrument, address history) are absent.",
            "Inputs are clipped to the range seen during training before scoring, so "
            "an order far larger than anything in the source dataset is treated as the "
            "largest the model has an opinion about rather than as an unseen point.",
            "Roughly 2.2% of orders failed, so the positive class is small and the "
            "confidence interval around recall is correspondingly wide.",
        ],
        "generated_at": datetime.now().isoformat(timespec="seconds"),
    }
    REPORTS_DIR.mkdir(parents=True, exist_ok=True)
    REPORT_PATH.write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(f"\n  Metrics written to {REPORT_PATH.relative_to(ROOT)}")

    if not args.no_save:
        import joblib

        MODELS_DIR.mkdir(parents=True, exist_ok=True)
        joblib.dump({
            "pipeline": calibrated,
            "feature_names": FEATURE_ORDER,
            "model_version": f"order-risk-{best['model'].lower()}-olist-v1",
            "recommended_threshold": high,
            "medium_threshold": medium,
            "calibrated": True,
            "base_failure_rate": meta["base_failure_rate"],
            "category_rates": meta["category_rates"],
            "category_mean_price": meta["category_mean_price"],
            "feature_clip": clip,
            "rate_prior_strength": RATE_PRIOR_STRENGTH,
            "new_seller_order_threshold": NEW_SELLER_ORDER_THRESHOLD,
            "trained_at": report["generated_at"],
        }, BUNDLE_PATH)
        print(f"  Model written to   {BUNDLE_PATH.relative_to(ROOT)}")

    print("\n  This model predicts order failure, not fraud.\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
