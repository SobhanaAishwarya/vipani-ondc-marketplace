"""What the order-risk gate would have prevented, on real outcomes.

The assignment asks the system to "demonstrate ... reduced transaction
disputes". A live before/after is not available: this deployment has no
disputes to compare against, and a gate that blocks an order destroys the
evidence of what that order would have done - the selective-labels problem.

What IS available is 19,442 real Olist orders held out of training, each with
the outcome actually recorded in the source file. Replaying the gate over them
answers a narrower question honestly:

    "If this gate had been running during the test period, how many failures
     would it have stopped, and how many good orders would it have blocked?"

That is a counterfactual on real labels, not a live measurement, and the report
says so. Every number below is computed; nothing is assumed.

    python ml/fraud_detection/gate_counterfactual.py
"""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np

from train_order_risk import (  # noqa: E402  - same package, shared data prep
    BUNDLE_PATH,
    FEATURE_ORDER,
    REPORTS_DIR,
    TRAIN_FRACTION,
    build_dataset,
)

REPORT_PATH = REPORTS_DIR / "gate_counterfactual.json"


def main() -> int:
    import joblib
    import pandas as pd

    print("=" * 78)
    print("  ORDER-RISK GATE - counterfactual on real Olist outcomes")
    print("=" * 78)

    if not BUNDLE_PATH.exists():
        print(f"\n  No model at {BUNDLE_PATH}.")
        print("  Run: python ml/fraud_detection/train_order_risk.py")
        return 1

    bundle = joblib.load(BUNDLE_PATH)
    pipeline = bundle["pipeline"]
    clip = bundle.get("feature_clip") or {}

    rows, labels, stamps, _meta = build_dataset()
    frame = pd.DataFrame(rows, columns=FEATURE_ORDER)
    y = np.asarray(labels)

    cut = int(len(frame) * TRAIN_FRACTION)
    X_test, y_test = frame.iloc[cut:].copy(), y[cut:]
    cutoff = stamps[cut]

    # the same clipping the service applies, so this replays what would really
    # have been scored rather than an idealised version of it
    for name, (low, high) in clip.items():
        if name in X_test.columns:
            X_test[name] = X_test[name].clip(float(low), float(high))

    scores = pipeline.predict_proba(X_test)[:, 1]
    total = len(y_test)
    failures = int(y_test.sum())
    base_rate = failures / total

    print(f"\n  test period begins              {cutoff:%Y-%m-%d}")
    print(f"  orders in the test period       {total:,}")
    print(f"  of those, actually failed       {failures:,}  ({base_rate:.3%})")

    shipped_high = float(bundle.get("recommended_threshold", 0.0))
    shipped_warn = float(bundle.get("medium_threshold", 0.0))

    # A spread of operating points, so the trade-off is visible rather than a
    # single flattering row. The two the service actually uses are marked.
    candidates = sorted({
        shipped_high, shipped_warn,
        *[float(np.quantile(scores, q)) for q in (0.90, 0.95, 0.98, 0.99, 0.995, 0.999)],
    })

    print("\n  If the gate had been live during the test period:\n")
    print(f"  {'threshold':>10}  {'held':>7}  {'% orders':>9}  {'failures':>9}  "
          f"{'% of all':>9}  {'good':>7}  {'precision':>10}  {'lift':>6}")
    print(f"  {'':>10}  {'':>7}  {'held':>9}  {'prevented':>9}  "
          f"{'failures':>9}  {'blocked':>7}  {'':>10}  {'':>6}")
    print("  " + "-" * 76)

    table = []
    for threshold in candidates:
        held_mask = scores >= threshold
        held = int(held_mask.sum())
        if held == 0:
            continue
        prevented = int(y_test[held_mask].sum())
        good_blocked = held - prevented
        precision = prevented / held
        row = {
            "threshold": round(float(threshold), 6),
            "orders_held": held,
            "share_of_orders_held": round(held / total, 6),
            "failures_prevented": prevented,
            "share_of_all_failures_prevented": round(prevented / failures, 6),
            "good_orders_blocked": good_blocked,
            "precision": round(precision, 6),
            "lift_over_base_rate": round(precision / base_rate, 3) if base_rate else None,
            "is_service_hold_threshold": abs(threshold - shipped_high) < 1e-12,
            "is_service_warn_threshold": abs(threshold - shipped_warn) < 1e-12,
        }
        table.append(row)
        mark = "  <- hold band" if row["is_service_hold_threshold"] else (
               "  <- warn band" if row["is_service_warn_threshold"] else "")
        print(f"  {threshold:>10.4f}  {held:>7,}  {held/total:>8.3%}  {prevented:>9,}  "
              f"{prevented/failures:>8.2%}  {good_blocked:>7,}  {precision:>9.2%}  "
              f"{row['lift_over_base_rate'] or 0:>5.1f}x{mark}")

    live = next((r for r in table if r["is_service_hold_threshold"]), None)
    if live:
        print(f"\n  At the threshold the service actually ships ({live['threshold']:.4f}):")
        print(f"    it would have held {live['orders_held']:,} of {total:,} orders"
              f" ({live['share_of_orders_held']:.3%})")
        print(f"    preventing {live['failures_prevented']:,} failures"
              f" ({live['share_of_all_failures_prevented']:.2%} of all of them)")
        print(f"    and blocking {live['good_orders_blocked']:,} orders that would have been fine")

    print("\n  Read this honestly:")
    print("    - a counterfactual on historical labels, NOT a live dispute reduction")
    print("    - the shipped hold band is deliberately conservative, so it prevents little")
    print("    - lowering it prevents more failures and blocks more good orders;"
          " the table shows that trade")
    print("    - 'failure' here is an order that never reached delivered, which is")
    print("      broader than a dispute: every dispute is a failure, not every")
    print("      failure becomes a dispute")

    REPORTS_DIR.mkdir(parents=True, exist_ok=True)
    REPORT_PATH.write_text(json.dumps({
        "WHAT_THIS_IS": (
            "A counterfactual replay of the order-risk gate over real Olist orders "
            "held out of training. It estimates failures the gate would have "
            "prevented. It is NOT a measured reduction in live disputes, and this "
            "deployment has no live dispute history to compare against."
        ),
        "dataset": "Olist Brazilian E-Commerce (CC BY-NC-SA 4.0)",
        "model": bundle.get("model_version"),
        "test_period_begins": cutoff.isoformat(),
        "orders_in_test_period": total,
        "failures_in_test_period": failures,
        "base_failure_rate": round(base_rate, 6),
        "service_hold_threshold": shipped_high,
        "service_warn_threshold": shipped_warn,
        "operating_points": table,
        "limitations": [
            "Historical counterfactual, not a live A/B comparison.",
            "A blocked order's true outcome is unobservable in production "
            "(selective labels); this works only because the labels are historical.",
            "'Failure' means the order never reached delivered - broader than a dispute.",
            "Trained on a Brazilian marketplace 2016-2018; transfer is assumed, not proven.",
        ],
    }, indent=2), encoding="utf-8")
    print(f"\n  Written to {REPORT_PATH.relative_to(Path.cwd()) if REPORT_PATH.is_relative_to(Path.cwd()) else REPORT_PATH}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
