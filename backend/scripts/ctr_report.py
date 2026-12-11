"""CTR study report - what real people actually clicked, with its error bars.

WHAT THIS IS
------------
KPI 3 on the brief asks for "a recommendation engine with improved CTR by 20%".
A click-through rate is a statement about human behaviour, so it cannot be
computed from a model, a dataset or a simulation - only from people clicking.
This script reads the impressions and clicks that real sessions wrote to
`recommendation_events` and reports the difference between the two arms of the
live experiment.

WHAT IT REFUSES TO DO
---------------------
It will not print a bare percentage. A small study produces a large,
unavoidable margin of error, and "+34% CTR" from forty clicks is a number that
reads as a finding and is in fact noise. Every figure here carries a 95%
confidence interval, the difference carries a significance test, and the script
states plainly whether the sample can support the KPI claim at all.

If the result is not significant, that is reported as "not demonstrated", not
as a failure and not as a success. An underpowered study that points the right
way is still evidence; it is just weaker evidence than its point estimate
suggests, and it should be written up as such.

Run it with the backend stopped, or at least idle:

    cd backend
    python scripts\ctr_report.py

Writes ml/reports/ctr_study.json beside the other KPI evidence.
"""

from __future__ import annotations

import argparse
import json
import math
import sys
from datetime import datetime, timezone
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parents[1]
PROJECT_DIR = BACKEND_DIR.parent
sys.path.insert(0, str(BACKEND_DIR))

from sqlalchemy import case, func  # noqa: E402

from app.database.session import SessionLocal  # noqa: E402
from app.models.models import RecommendationEvent, User  # noqa: E402

REPORTS_DIR = PROJECT_DIR / "ml" / "reports"
OUT_PATH = REPORTS_DIR / "ctr_study.json"

# The brief's target: the hybrid recommender should lift CTR by 20% relative to
# the baseline. Not 20 percentage points - 20 percent of the baseline rate.
KPI_RELATIVE_LIFT = 0.20

BASELINE_ARM = "popularity-baseline"
HYBRID_ARM = "hybrid"

# What the hybrid engine logs for a buyer it knows nothing about yet. This is
# NOT a third arm - it is the hybrid arm degrading to popularity because it has
# no history to personalise from.
COLD_START_STRATEGY = "popularity-fallback"


# ----------------------------------------------------------------- statistics


def normal_cdf(z: float) -> float:
    """P(Z <= z) for a standard normal, without pulling in scipy."""
    return 0.5 * (1.0 + math.erf(z / math.sqrt(2.0)))


def wilson_interval(clicks: int, impressions: int, z: float = 1.96) -> tuple[float, float]:
    """95% confidence interval for a proportion, Wilson score method.

    Wilson rather than the textbook normal approximation because CTRs are small
    and samples here are small, which is exactly where the normal approximation
    produces intervals that run below zero and lie about the lower bound.
    """
    if impressions == 0:
        return (0.0, 0.0)
    p = clicks / impressions
    denom = 1 + z * z / impressions
    centre = (p + z * z / (2 * impressions)) / denom
    margin = (z / denom) * math.sqrt(p * (1 - p) / impressions + z * z / (4 * impressions**2))
    return (max(0.0, centre - margin), min(1.0, centre + margin))


def two_proportion_test(c1: int, n1: int, c2: int, n2: int) -> dict:
    """Pooled two-proportion z-test: is arm 2's rate different from arm 1's?"""
    if n1 == 0 or n2 == 0:
        return {"testable": False, "reason": "one arm has no impressions"}
    p1, p2 = c1 / n1, c2 / n2
    pooled = (c1 + c2) / (n1 + n2)
    se = math.sqrt(pooled * (1 - pooled) * (1 / n1 + 1 / n2))
    if se == 0:
        return {"testable": False, "reason": "no clicks in either arm"}
    z = (p2 - p1) / se
    p_value = 2 * (1 - normal_cdf(abs(z)))
    return {
        "testable": True,
        "z_statistic": round(z, 4),
        "p_value": round(p_value, 4),
        "significant_at_0.05": p_value < 0.05,
    }


def impressions_needed(baseline_rate: float, relative_lift: float) -> int | None:
    """Impressions PER ARM to detect `relative_lift` at 80% power, alpha 0.05.

    This is the number that tells you whether the study you ran could ever have
    found the effect you were looking for. Running fewer and reporting a null
    result as 'no improvement' is a misreading of your own data.
    """
    if baseline_rate <= 0 or baseline_rate >= 1:
        return None
    p1 = baseline_rate
    p2 = min(0.999999, baseline_rate * (1 + relative_lift))
    if p2 <= p1:
        return None
    z_alpha, z_beta = 1.959964, 0.841621  # two-sided 0.05, power 0.80
    p_bar = (p1 + p2) / 2
    numerator = (
        z_alpha * math.sqrt(2 * p_bar * (1 - p_bar))
        + z_beta * math.sqrt(p1 * (1 - p1) + p2 * (1 - p2))
    ) ** 2
    return math.ceil(numerator / ((p2 - p1) ** 2))


# ----------------------------------------------------------------------- data


def collect(db, include_demo: bool) -> dict:
    query = db.query(
        RecommendationEvent.strategy,
        func.count(RecommendationEvent.id),
        func.sum(case((RecommendationEvent.clicked.is_(True), 1), else_=0)),
        func.sum(case((RecommendationEvent.purchased.is_(True), 1), else_=0)),
        func.count(func.distinct(RecommendationEvent.buyer_id)),
    )
    if not include_demo:
        query = query.filter(RecommendationEvent.is_demo.is_(False))
    rows = query.group_by(RecommendationEvent.strategy).all()

    arms = {}
    for strategy, impressions, clicks, purchases, buyers in rows:
        impressions, clicks = int(impressions or 0), int(clicks or 0)
        low, high = wilson_interval(clicks, impressions)
        arms[strategy] = {
            "strategy": strategy,
            "distinct_buyers": int(buyers or 0),
            "impressions": impressions,
            "clicks": clicks,
            "purchases": int(purchases or 0),
            "ctr": round(clicks / impressions, 5) if impressions else 0.0,
            "ctr_95_ci": [round(low, 5), round(high, 5)],
        }
    return arms


def build_report(db, include_demo: bool) -> dict:
    arms = collect(db, include_demo)
    baseline = arms.get(BASELINE_ARM)
    hybrid = next((a for k, a in arms.items() if k.startswith(HYBRID_ARM)), None)

    total_buyers = db.query(func.count(User.id)).scalar() or 0

    report = {
        "WHAT_THIS_IS": (
            "A live click-through-rate comparison between the hybrid recommender "
            "and a popularity baseline, measured from real clicks by real people "
            "using this deployment. It is NOT the offline ranking evaluation, "
            "which is a different claim reported in ranking_evaluation.json."
        ),
        "kpi": "Recommendation engine with improved CTR by 20% (relative)",
        "kpi_relative_lift_target": KPI_RELATIVE_LIFT,
        "demo_events_included": include_demo,
        "registered_users_in_database": int(total_buyers),
        "arms": list(arms.values()),
        "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
    }

    # Cold start is the trap in this experiment. A buyer with no browsing
    # history gets "popularity-fallback" from the hybrid engine - which is the
    # same popularity ranking the control arm serves. Those impressions compare
    # popularity against popularity and would silently dilute the result toward
    # zero, so they are counted and reported, never folded into the comparison.
    cold = arms.get(COLD_START_STRATEGY)
    report["cold_start"] = {
        "strategy": COLD_START_STRATEGY,
        "impressions": cold["impressions"] if cold else 0,
        "buyers": cold["distinct_buyers"] if cold else 0,
        "excluded_from_comparison": True,
        "why": (
            "A buyer with no view history receives the popularity ranking from "
            "BOTH arms, so these impressions carry no information about the "
            "hybrid engine. Participants must open several product pages before "
            "their recommendations mean anything."
        ),
    }

    if not baseline or not hybrid:
        report["verdict"] = "NO DATA"
        report["explanation"] = (
            "Both arms need impressions before anything can be compared. "
            "Found: " + (", ".join(sorted(arms)) or "no recommendation events at all") + ". "
            "Check that RECOMMENDATION_AB_SPLIT is strictly between 0 and 1, and "
            "that more than one buyer account has browsed the products page - arm "
            "assignment is per buyer, so a single account only ever sees one arm."
        )
        if cold and cold["impressions"]:
            report["explanation"] += (
                f" NOTE: {cold['impressions']} impressions were logged as "
                f"'{COLD_START_STRATEGY}' across {cold['distinct_buyers']} buyers. "
                "Those are cold-start sessions: the participants never opened enough "
                "product pages for the hybrid engine to have anything to personalise "
                "from, so it served popularity instead. The study needs to be re-run "
                "with a browsing warm-up before the recommendations are shown."
            )
        return report

    n1, c1 = baseline["impressions"], baseline["clicks"]
    n2, c2 = hybrid["impressions"], hybrid["clicks"]
    test = two_proportion_test(c1, n1, c2, n2)
    report["significance"] = test

    if baseline["ctr"] > 0:
        lift = (hybrid["ctr"] - baseline["ctr"]) / baseline["ctr"]
        report["relative_lift_percent"] = round(100 * lift, 2)
        report["absolute_lift_percentage_points"] = round(
            100 * (hybrid["ctr"] - baseline["ctr"]), 3
        )
    else:
        lift = None
        report["relative_lift_percent"] = None
        report["note_on_lift"] = "Baseline CTR is zero, so a relative lift is undefined."

    required = impressions_needed(baseline["ctr"] or 0.05, KPI_RELATIVE_LIFT)
    report["power"] = {
        "impressions_per_arm_observed": {"baseline": n1, "hybrid": n2},
        "impressions_per_arm_needed_for_80_percent_power": required,
        "assumed_baseline_rate": baseline["ctr"] or 0.05,
        "adequately_powered": bool(required and min(n1, n2) >= required),
    }

    # The verdict is deliberately conservative. A point estimate above target
    # with a p-value above 0.05 is "pointed the right way", not "met".
    if not test.get("testable"):
        report["verdict"] = "NOT MEASURABLE"
        report["explanation"] = test.get("reason", "the test could not be computed")
    elif test["significant_at_0.05"] and lift is not None and lift >= KPI_RELATIVE_LIFT:
        report["verdict"] = "MET"
        report["explanation"] = (
            f"Hybrid CTR {hybrid['ctr']:.3f} vs baseline {baseline['ctr']:.3f}, a "
            f"{100 * lift:.1f}% relative lift, p={test['p_value']}. The difference is "
            "statistically significant and clears the 20% target."
        )
    elif test["significant_at_0.05"]:
        report["verdict"] = "SIGNIFICANT BUT BELOW TARGET"
        report["explanation"] = (
            f"The arms differ significantly (p={test['p_value']}), but the relative "
            f"lift of {100 * lift:.1f}% is below the 20% the brief asks for."
        )
    else:
        direction = "toward the hybrid" if lift and lift > 0 else "toward the baseline"
        report["verdict"] = "NOT DEMONSTRATED - UNDERPOWERED"
        report["explanation"] = (
            (
                f"The point estimate is {100 * lift:.1f}% {direction}, but p={test['p_value']} "
                f"and the confidence intervals overlap, so this sample cannot distinguish "
                f"the arms. Detecting a 20% relative lift at this baseline rate needs about "
                f"{required:,} impressions per arm; this study has {min(n1, n2):,}. "
                "Report the direction, not the number, and cite the offline ranking "
                "evaluation as the stronger evidence."
            )
            if required
            else "Not enough data to test."
        )

    report["how_to_read_this"] = [
        "CTR here counts clicks on recommended products only, not all browsing.",
        "Arm assignment is per buyer and stable, so one person is always in one arm.",
        "A confidence interval that spans the other arm's point estimate means the "
        "two arms are not distinguishable in this sample, whatever the headline says.",
        "This is a live measurement of this deployment. It is not transferable to "
        "ONDC at large, and it is a different claim from the offline NDCG result.",
    ]
    return report


def main() -> int:
    parser = argparse.ArgumentParser(description="CTR study report for KPI 3")
    parser.add_argument(
        "--include-demo",
        action="store_true",
        help="include events flagged is_demo (walkthroughs, scripted runs). Off by "
        "default, because a CTR is about people, and scripted clicks are not people.",
    )
    args = parser.parse_args()

    db = SessionLocal()
    try:
        report = build_report(db, include_demo=args.include_demo)
    finally:
        db.close()

    REPORTS_DIR.mkdir(parents=True, exist_ok=True)
    OUT_PATH.write_text(json.dumps(report, indent=2), encoding="utf-8")

    print()
    print("=" * 72)
    print("  CTR STUDY - KPI 3")
    print("=" * 72)
    for arm in report["arms"]:
        lo, hi = arm["ctr_95_ci"]
        print(
            f"  {arm['strategy']:<22} {arm['clicks']:>5} clicks / {arm['impressions']:>6} "
            f"impressions   CTR {arm['ctr']:.3f}  95% CI [{lo:.3f}, {hi:.3f}]  "
            f"({arm['distinct_buyers']} buyers)"
        )
    if report.get("relative_lift_percent") is not None:
        print(
            f"\n  Relative lift : {report['relative_lift_percent']:+.2f}%   "
            f"(target {KPI_RELATIVE_LIFT * 100:.0f}%)"
        )
    if report.get("significance", {}).get("testable"):
        print(f"  p-value       : {report['significance']['p_value']}")
    if report.get("power", {}).get("impressions_per_arm_needed_for_80_percent_power"):
        need = report["power"]["impressions_per_arm_needed_for_80_percent_power"]
        print(f"  Needed/arm    : ~{need:,} impressions for 80% power")
    cold_info = report.get("cold_start")
    if cold_info and cold_info["impressions"]:
        print(
            f"\n  !! {cold_info['impressions']} cold-start impressions "
            f"({cold_info['buyers']} buyers) EXCLUDED - the hybrid engine served "
            f"popularity to these\n     buyers because they had no view history. "
            "They tell you nothing about the hybrid engine."
        )

    print(f"\n  VERDICT: {report['verdict']}")
    print(f"  {report.get('explanation', '')}")
    print()
    print(f"  Written to {OUT_PATH.relative_to(PROJECT_DIR)}")
    print("=" * 72)
    print()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
