"""Offline recommendation evaluation on real purchase histories.

WHAT THIS REPLACES
==================
This project previously reported a click-through-rate improvement produced by a
simulated user population. A CTR figure describes what real people clicked, and
no real people were involved, so that number was not a measurement of anything
that happened. It has been removed.

What is measured instead is what an offline log can honestly support: how well
the ranking the engine produces recovers items that real customers actually
went on to buy. The data is the UCI Online Retail II transaction log (CC BY
4.0) - the same file that produced this project's catalogue, so the items being
ranked are the items in the database, not stand-ins.

    Metric family : offline ranking quality (top-K retrieval)
    Metrics       : Precision@K, Recall@K, MAP@K, NDCG@K, HitRate@K, coverage
    Data          : UCI Online Retail II, 2009-12-01 to 2011-12-09
    Protocol      : temporal hold-out; models fit on the earlier period only
    Baselines     : random ranking, popularity ranking
    System        : the production hybrid engine (ml/recommendation/engine.py)

WHAT THIS IS NOT
----------------
  * It is NOT a click-through rate. Nothing here says a user clicked anything.
  * It is NOT an A/B test. There is no live traffic and no randomised exposure.
  * It does NOT show that the engine would lift sales. Offline ranking quality
    is a proxy that is known to correlate imperfectly with online outcomes.

PROTOCOL
--------
  1. Clean the transaction log with the same rules as the catalogue ingestion:
     cancellations (invoice starting with C) removed, non-positive quantity or
     price removed, administrative stock codes removed, rows with no customer
     id removed (they cannot be attributed to a buyer).
  2. Split by TIME, not at random: every purchase before the cutoff is training
     data, every purchase after it is test data. A random split would let a
     model learn from the future, which inflates every metric below.
  3. Fit each model on the training period only.
  4. For each evaluated customer, rank the whole candidate catalogue and take
     the top K. Items the customer already bought in the training period are
     excluded from the ranking, so the task is to find items that are NEW to
     that customer. The ground truth is therefore the set of test-period items
     the customer had not bought before the cutoff.
  5. Customers with too little training history, or with no new item in the
     test period, are skipped: there is nothing to predict for them. The
     number skipped is reported.

Run:  python ml/recommendation/evaluate_ranking.py
      python ml/recommendation/evaluate_ranking.py --max-users 500
"""
from __future__ import annotations

import argparse
import csv
import json
import math
import random
import sys
from collections import defaultdict
from datetime import datetime
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[2]
BACKEND = ROOT / "backend"
sys.path.insert(0, str(BACKEND))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from engine import Interaction, ProductRecord, RecommendationEngine  # noqa: E402

RAW_CSV = ROOT / "data" / "raw" / "online_retail_II.csv"
REPORT = ROOT / "ml" / "reports" / "ranking_evaluation.json"

DATA_LABEL = (
    "OFFLINE RECOMMENDATION EVALUATION on real purchase histories from the UCI "
    "Online Retail II dataset (CC BY 4.0). These are ranking-quality metrics "
    "computed on a temporal hold-out. They are NOT click-through rates, NOT an "
    "A/B test, and NOT a measurement of live user behaviour."
)

K_VALUES = (5, 10, 20)
MIN_TRAIN_ITEMS = 5          # a buyer needs some history to be personalised
TEST_SPLIT_QUANTILE = 0.80   # last 20% of the timeline is held out
SEED = 20260920


# --------------------------------------------------------------------------- #
# Data
# --------------------------------------------------------------------------- #
def load_transactions() -> list[tuple[int, str, datetime]]:
    """(customer_id, stock_code, timestamp) for every valid purchase line."""
    if not RAW_CSV.exists():
        raise SystemExit(
            f"{RAW_CSV} is missing. Run:\n"
            "    python backend/data_ingestion/product_ingestion.py\n"
            "No interactions are generated to stand in for the real log."
        )

    rows: list[tuple[int, str, datetime]] = []
    dropped = defaultdict(int)
    with RAW_CSV.open(newline="", encoding="utf-8-sig", errors="replace") as fh:
        for row in csv.DictReader(fh):
            invoice = (row.get("Invoice") or "").strip()
            code = (row.get("StockCode") or "").strip()
            customer = (row.get("Customer ID") or "").strip()

            if invoice.upper().startswith("C"):
                dropped["cancellation"] += 1
                continue
            if not customer:
                # ~22% of the file. Unattributable, so unusable as a history.
                dropped["no_customer_id"] += 1
                continue
            if not code or not code[0].isdigit():
                dropped["non_product_code"] += 1
                continue
            try:
                quantity = int(float(row.get("Quantity") or 0))
                price = float(row.get("Price") or 0)
                stamp = datetime.strptime(row["InvoiceDate"].strip(), "%Y-%m-%d %H:%M:%S")
                buyer = int(float(customer))
            except (ValueError, KeyError):
                dropped["unparseable"] += 1
                continue
            if quantity <= 0 or price <= 0:
                dropped["non_positive"] += 1
                continue

            rows.append((buyer, code, stamp))

    if not rows:
        raise SystemExit("No usable transactions were found; refusing to continue.")
    return rows, dict(dropped)


def load_catalogue() -> tuple[list[ProductRecord], dict[str, int]]:
    """The real catalogue rows this dataset produced, read from the database.

    Only the Online Retail II participant's items are candidates. The other
    participant's catalogue comes from a different marketplace with its own
    customers; ranking it against these histories would be measuring nothing.
    """
    from app.database.session import SessionLocal
    from app.models.models import Product, Seller, TrustScore

    db = SessionLocal()
    try:
        rows = (
            db.query(Product, Seller, TrustScore)
            .join(Seller, Product.seller_id == Seller.id)
            .outerjoin(TrustScore, TrustScore.seller_id == Seller.id)
            .filter(Product.is_active.is_(True))
            .filter(Product.source_name == "UCI Online Retail II")
            .all()
        )
        records, by_code = [], {}
        for product, seller, trust in rows:
            records.append(
                ProductRecord(
                    id=product.id, name=product.name, category=product.category,
                    description=product.description or "", price=float(product.price),
                    rating=float(product.rating), rating_count=int(product.rating_count),
                    stock=int(product.stock), seller_id=seller.id,
                    seller_name=seller.business_name,
                    seller_trust=float(seller.trust_score),
                    seller_fraud_flags=int(trust.fraud_flags) if trust else 0,
                    image_url=product.image_url,
                )
            )
            if product.source_id:
                by_code[product.source_id] = product.id
        return records, by_code
    finally:
        db.close()


# --------------------------------------------------------------------------- #
# Metrics
# --------------------------------------------------------------------------- #
def dcg(relevances: list[int]) -> float:
    return sum(rel / math.log2(rank + 2) for rank, rel in enumerate(relevances))


def evaluate_ranking(ranked: list[int], truth: set[int], k: int) -> dict[str, float]:
    top = ranked[:k]
    hits = [1 if item in truth else 0 for item in top]
    n_hits = sum(hits)

    precision = n_hits / k
    recall = n_hits / len(truth)
    hit_rate = 1.0 if n_hits else 0.0

    # Average precision at K, normalised by the best achievable at K.
    running, ap = 0, 0.0
    for rank, hit in enumerate(hits, start=1):
        if hit:
            running += 1
            ap += running / rank
    ap /= min(len(truth), k)

    ideal = dcg([1] * min(len(truth), k))
    ndcg = dcg(hits) / ideal if ideal else 0.0

    return {"precision": precision, "recall": recall, "map": ap,
            "ndcg": ndcg, "hit_rate": hit_rate}


# --------------------------------------------------------------------------- #
# Models under test
# --------------------------------------------------------------------------- #
class PopularityRanker:
    """What a marketplace does with no personalisation at all: rank by the
    engine's own Bayesian-damped popularity score, identically for everyone."""

    name = "popularity"

    def __init__(self, engine: RecommendationEngine):
        order = np.argsort(-engine.popularity)
        self.ranking = [engine.id_by_index[int(i)] for i in order]

    def recommend(self, buyer_id: int, seen: set[int], k: int) -> list[int]:
        out = [pid for pid in self.ranking if pid not in seen]
        return out[:k]


class RandomRanker:
    """The floor. Any model that cannot beat this has learned nothing."""

    name = "random"

    def __init__(self, engine: RecommendationEngine, seed: int = SEED):
        self.items = [p.id for p in engine.products]
        self.rng = random.Random(seed)

    def recommend(self, buyer_id: int, seen: set[int], k: int) -> list[int]:
        pool = [pid for pid in self.items if pid not in seen]
        self.rng.shuffle(pool)
        return pool[:k]


class HybridRanker:
    """The engine this application actually serves: TF-IDF content similarity +
    item-item collaborative filtering + damped popularity, blended by history
    length and re-ranked by the buyer-seller matching score."""

    name = "hybrid"

    def __init__(self, engine: RecommendationEngine):
        self.engine = engine

    def recommend(self, buyer_id: int, seen: set[int], k: int) -> list[int]:
        scored = self.engine.recommend(buyer_id, top_n=k, exclude_purchased=True)
        return [s.product.id for s in scored]


# --------------------------------------------------------------------------- #
# Evaluation
# --------------------------------------------------------------------------- #
def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--max-users", type=int, default=1000,
                        help="cap the number of evaluated customers (sampled with a "
                             "fixed seed, so the run is reproducible)")
    args = parser.parse_args()

    print("=" * 78)
    print("  OFFLINE RECOMMENDATION EVALUATION")
    print("=" * 78)
    print(DATA_LABEL)
    print()

    transactions, dropped = load_transactions()
    products, id_by_code = load_catalogue()
    if not products:
        raise SystemExit(
            "The catalogue holds no Online Retail II products. Run "
            "`python backend/scripts/seed.py --reset` first."
        )
    print(f"  transaction lines usable        {len(transactions):,}")
    print(f"  rows dropped                    {dropped}")
    print(f"  catalogue items (candidates)    {len(products):,}")

    # --- temporal split ----------------------------------------------------
    stamps = np.array([t.timestamp() for _, _, t in transactions])
    cutoff_ts = float(np.quantile(stamps, TEST_SPLIT_QUANTILE))
    cutoff = datetime.fromtimestamp(cutoff_ts)
    print(f"  temporal cutoff                 {cutoff:%Y-%m-%d %H:%M} "
          f"(first {TEST_SPLIT_QUANTILE:.0%} of the timeline is training data)")

    train_items: dict[int, set[int]] = defaultdict(set)
    test_items: dict[int, set[int]] = defaultdict(set)
    train_interactions: list[Interaction] = []
    unmapped = 0

    for buyer, code, stamp in transactions:
        product_id = id_by_code.get(code)
        if product_id is None:
            unmapped += 1
            continue
        if stamp.timestamp() <= cutoff_ts:
            if product_id not in train_items[buyer]:
                train_interactions.append(
                    Interaction(buyer_id=buyer, product_id=product_id,
                                interaction_type="PURCHASE")
                )
            train_items[buyer].add(product_id)
        else:
            test_items[buyer].add(product_id)

    print(f"  training interactions           {len(train_interactions):,}")
    print(f"  lines whose stock code is not in the catalogue  {unmapped:,}")

    # --- who can be evaluated ---------------------------------------------
    candidates, skipped_short, skipped_no_new = [], 0, 0
    for buyer, truth in test_items.items():
        history = train_items.get(buyer, set())
        if len(history) < MIN_TRAIN_ITEMS:
            skipped_short += 1
            continue
        novel = truth - history
        if not novel:
            skipped_no_new += 1
            continue
        candidates.append((buyer, novel))

    candidates.sort(key=lambda pair: pair[0])
    eligible = len(candidates)
    rng = random.Random(SEED)
    if args.max_users and len(candidates) > args.max_users:
        candidates = rng.sample(candidates, args.max_users)
    print(f"  customers eligible              {eligible:,}")
    print(f"  customers evaluated             {len(candidates):,}"
          + ("" if len(candidates) == eligible else f"  (sampled, seed {SEED})"))
    print(f"  skipped, history < {MIN_TRAIN_ITEMS} items      {skipped_short:,}")
    print(f"  skipped, no new item in test    {skipped_no_new:,}")
    if not candidates:
        raise SystemExit("No customer meets the evaluation criteria.")

    # --- fit ---------------------------------------------------------------
    print("\n  Fitting the production engine on the training period ...")
    engine = RecommendationEngine(products, train_interactions)
    print(f"  interaction matrix density      {engine.cf_density:.5f}")
    print(f"  collaborative signal usable     {engine.cf_usable}")

    models = [RandomRanker(engine), PopularityRanker(engine), HybridRanker(engine)]

    # --- score -------------------------------------------------------------
    max_k = max(K_VALUES)
    results: dict[str, dict] = {}
    for model in models:
        totals = {k: defaultdict(float) for k in K_VALUES}
        shown: set[int] = set()
        print(f"\n  Evaluating {model.name} ...", end="", flush=True)
        for n, (buyer, truth) in enumerate(candidates, start=1):
            ranked = model.recommend(buyer, train_items.get(buyer, set()), max_k)
            shown.update(ranked[:10])
            for k in K_VALUES:
                for metric, value in evaluate_ranking(ranked, truth, k).items():
                    totals[k][metric] += value
            if n % 250 == 0:
                print(".", end="", flush=True)
        n_users = len(candidates)
        results[model.name] = {
            "at_k": {
                str(k): {m: round(v / n_users, 5) for m, v in totals[k].items()}
                for k in K_VALUES
            },
            "catalogue_coverage_at_10": round(len(shown) / len(products), 5),
        }
        print(" done")

    # --- report ------------------------------------------------------------
    print("\n" + "=" * 78)
    print(f"  RESULTS over {len(candidates):,} customers, "
          f"{len(products):,} candidate items")
    print("=" * 78)
    header = f"  {'model':<12}{'K':>4}{'Prec@K':>10}{'Recall@K':>11}{'MAP@K':>9}{'NDCG@K':>9}{'Hit@K':>8}"
    print(header)
    print("  " + "-" * (len(header) - 2))
    for name, payload in results.items():
        for k in K_VALUES:
            m = payload["at_k"][str(k)]
            print(f"  {name:<12}{k:>4}{m['precision']:>10.4f}{m['recall']:>11.4f}"
                  f"{m['map']:>9.4f}{m['ndcg']:>9.4f}{m['hit_rate']:>8.4f}")
        print()
    print("  Catalogue coverage @10 "
          + ", ".join(f"{n}: {p['catalogue_coverage_at_10']:.3f}" for n, p in results.items()))

    baseline = results["popularity"]["at_k"]["10"]["ndcg"]
    hybrid = results["hybrid"]["at_k"]["10"]["ndcg"]
    relative = ((hybrid - baseline) / baseline * 100) if baseline else None

    payload = {
        "DATA_LABEL": DATA_LABEL,
        "metric_family": "offline ranking quality (top-K retrieval)",
        "dataset": {
            "name": "UCI Online Retail II",
            "licence": "CC BY 4.0",
            "url": "https://doi.org/10.24432/C5CG6D",
            "usable_transaction_lines": len(transactions),
            "rows_dropped_in_cleaning": dropped,
        },
        "protocol": {
            "split": "temporal hold-out",
            "cutoff": cutoff.isoformat(),
            "train_fraction_of_timeline": TEST_SPLIT_QUANTILE,
            "training_interactions": len(train_interactions),
            "candidate_items": len(products),
            "customers_eligible": eligible,
            "customers_evaluated": len(candidates),
            "customers_skipped_short_history": skipped_short,
            "customers_skipped_no_new_item": skipped_no_new,
            "minimum_training_items": MIN_TRAIN_ITEMS,
            "ground_truth": "test-period items the customer had not bought before the cutoff",
            "already_purchased_items_excluded_from_ranking": True,
            "seed": SEED,
        },
        "results": results,
        "headline": {
            "metric": "NDCG@10",
            "popularity_baseline": baseline,
            "hybrid_engine": hybrid,
            "relative_change_percent": round(relative, 2) if relative is not None else None,
        },
        "limitations": [
            "Offline ranking quality is a proxy for usefulness, not a measure of "
            "user behaviour. It cannot show that recommendations would be clicked "
            "or that sales would rise.",
            "The log records purchases only. There are no views, no impressions and "
            "no negative feedback, so an item that was never bought is treated as "
            "not relevant when it may simply never have been seen.",
            "Online Retail II is a single UK gift retailer. Every candidate item "
            "belongs to one seller and one category, so the matching-score "
            "re-ranking (seller trust, category affinity, price band) has almost no "
            "signal to work with here. It is exercised, not evaluated.",
            "The dataset has no ratings, so the rating term of the popularity score "
            "falls back to its prior for every item and contributes no ordering.",
            "The catalogue is a snapshot: items are ranked as they exist now, while "
            "the purchases span 2009-2011.",
            "Customers whose history is shorter than "
            f"{MIN_TRAIN_ITEMS} items are excluded, so these figures describe "
            "returning customers and say nothing about the cold-start case.",
        ],
        "generated_at": datetime.now().isoformat(timespec="seconds"),
    }
    REPORT.parent.mkdir(parents=True, exist_ok=True)
    REPORT.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    print(f"\n  Written to {REPORT.relative_to(ROOT)}")
    print("  This is an offline ranking evaluation. It is not a click-through rate.\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
