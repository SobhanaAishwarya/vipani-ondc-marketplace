"""Real seller behaviour from the Olist dataset, for trust scoring.

WHY THIS IS NOT LOADED AS ORDERS
--------------------------------
Olist's orders were placed by Olist's customers against Olist's sellers. They
are real, but they are not transactions of this marketplace. Writing them into
the `orders` table would make this application's dashboards report other
people's commerce as its own activity, which is exactly the misrepresentation
the data policy forbids.

So the observed facts that trust scoring actually needs are recorded in
`seller_performance`, with their provenance and observation window:

    delivered / cancelled / late / total orders, review scores, low reviews

The trust formula is unchanged. It now reads these real counts for an imported
participant, instead of counts derived from generated orders.

WHAT IS AND IS NOT A DISPUTE
----------------------------
Olist has no dispute or refund-claim field. A 1-2 star review is the closest
honest analogue of buyer dissatisfaction, so it is stored as `low_review_count`
and named for what it is. It is NOT counted as a dispute in the trust formula,
because it is not one.
"""
from __future__ import annotations

import argparse
import csv
import sys
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1]
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from app.database.session import SessionLocal, init_db  # noqa: E402
from app.models.models import Seller, SellerPerformance  # noqa: E402
from data_ingestion.common import (  # noqa: E402
    ALL_SOURCES,
    banner,
    download,
    record_source,
    validate_columns,
    write_metadata,
)

csv.field_size_limit(10_000_000)

DELIVERED = {"delivered"}
CANCELLED = {"canceled", "cancelled", "unavailable"}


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


def ingest(db) -> dict:
    orders_src = ALL_SOURCES["olist_orders"]
    items_src = ALL_SOURCES["olist_order_items"]
    reviews_src = ALL_SOURCES["olist_reviews"]

    orders_path = download(orders_src)
    items_path = download(items_src)
    reviews_path = download(reviews_src)
    for src, path in ((orders_src, orders_path), (items_src, items_path),
                      (reviews_src, reviews_path)):
        validate_columns(path, src)

    # Only sellers that were actually imported as participants are scored.
    imported = {
        s.source_id: s
        for s in db.query(Seller).filter(Seller.source_id.isnot(None)).all()
        if s.source_id and not s.source_id.startswith("online-retail")
    }
    if not imported:
        raise RuntimeError(
            "No dataset-sourced sellers found. Run product_ingestion.py first."
        )

    # order_id -> sellers involved (an order can span sellers)
    order_sellers: dict[str, set[str]] = defaultdict(set)
    rows_items = 0
    with items_path.open(newline="", encoding="utf-8-sig", errors="replace") as fh:
        for row in csv.DictReader(fh):
            rows_items += 1
            seller_id = row.get("seller_id")
            if seller_id in imported:
                order_sellers[row["order_id"]].add(seller_id)

    # order_id -> outcome
    stats_by_seller: dict[str, dict] = defaultdict(
        lambda: {"delivered": 0, "cancelled": 0, "late": 0, "total": 0,
                 "first": None, "last": None}
    )
    rows_orders = 0
    with orders_path.open(newline="", encoding="utf-8-sig", errors="replace") as fh:
        for row in csv.DictReader(fh):
            rows_orders += 1
            sellers = order_sellers.get(row["order_id"])
            if not sellers:
                continue
            status = (row.get("order_status") or "").strip().lower()
            purchased = _parse(row.get("order_purchase_timestamp"))
            delivered_at = _parse(row.get("order_delivered_customer_date"))
            promised = _parse(row.get("order_estimated_delivery_date"))

            for seller_id in sellers:
                bucket = stats_by_seller[seller_id]
                bucket["total"] += 1
                if status in DELIVERED:
                    bucket["delivered"] += 1
                    # "Late" is a real, checkable fact: delivered after the date
                    # the buyer was promised.
                    if delivered_at and promised and delivered_at > promised:
                        bucket["late"] += 1
                elif status in CANCELLED:
                    bucket["cancelled"] += 1
                if purchased:
                    if bucket["first"] is None or purchased < bucket["first"]:
                        bucket["first"] = purchased
                    if bucket["last"] is None or purchased > bucket["last"]:
                        bucket["last"] = purchased

    # review scores, attributed through the order to its seller(s)
    reviews_by_seller: dict[str, list[int]] = defaultdict(list)
    rows_reviews = 0
    with reviews_path.open(newline="", encoding="utf-8-sig", errors="replace") as fh:
        for row in csv.DictReader(fh):
            rows_reviews += 1
            sellers = order_sellers.get(row.get("order_id", ""))
            if not sellers:
                continue
            try:
                score = int(float(row.get("review_score") or 0))
            except ValueError:
                continue
            if 1 <= score <= 5:
                for seller_id in sellers:
                    reviews_by_seller[seller_id].append(score)

    now = datetime.now(timezone.utc).replace(tzinfo=None)
    written = 0
    for seller_id, seller in imported.items():
        bucket = stats_by_seller.get(seller_id)
        if not bucket:
            continue
        scores = reviews_by_seller.get(seller_id, [])

        row = (
            db.query(SellerPerformance)
            .filter(SellerPerformance.seller_id == seller.id)
            .first()
        ) or SellerPerformance(seller_id=seller.id)

        row.delivered_orders = bucket["delivered"]
        row.cancelled_orders = bucket["cancelled"]
        row.late_deliveries = bucket["late"]
        row.total_orders = bucket["total"]
        row.average_review_score = round(sum(scores) / len(scores), 3) if scores else None
        row.review_count = len(scores)
        row.low_review_count = sum(1 for s in scores if s <= 2)
        row.observation_start = bucket["first"]
        row.observation_end = bucket["last"]
        row.source_name = orders_src.name
        row.source_url = orders_src.url
        row.retrieved_at = now
        if row.id is None:
            db.add(row)
        written += 1

    stats = {
        "order_rows_in_source": rows_orders,
        "order_item_rows_in_source": rows_items,
        "review_rows_in_source": rows_reviews,
        "sellers_with_performance": written,
        "orders_attributed": sum(b["total"] for b in stats_by_seller.values()),
        "reviews_attributed": sum(len(v) for v in reviews_by_seller.values()),
    }
    # `rows_ingested` counts source rows actually used, so that it stays
    # comparable with `rows_in_source`. The number of records written is a
    # different quantity and is stated in the preprocessing note.
    record_source(
        db, orders_src, path=orders_path, rows_in_source=rows_orders,
        rows_ingested=stats["orders_attributed"],
        preprocessing=(
            "Joined orders to sellers through order_items and kept the orders belonging to "
            f"the {written} imported sellers. Counted delivered / cancelled / unavailable "
            "outcomes per seller, and counted a delivery as late when "
            "order_delivered_customer_date is after order_estimated_delivery_date. "
            f"Aggregated into {written} seller performance records - stored as observed "
            "seller performance, NOT as orders of this marketplace."
        ),
    )
    record_source(
        db, reviews_src, path=reviews_path, rows_in_source=rows_reviews,
        rows_ingested=stats["reviews_attributed"],
        preprocessing=(
            "Review scores attributed to the seller(s) of the reviewed order, for the "
            f"{written} imported sellers, and averaged per seller. 1-2 star reviews are "
            "counted separately as low reviews. They are NOT treated as disputes, because "
            "the dataset has no dispute field."
        ),
    )
    write_metadata(orders_src, orders_path, stats)
    return stats


def main() -> int:
    argparse.ArgumentParser(description="Ingest real seller performance.").parse_args()
    init_db()
    db = SessionLocal()
    try:
        banner("Seller performance from Olist orders + reviews (CC BY-NC-SA 4.0)")
        stats = ingest(db)
        for key, value in stats.items():
            print(f"  {key:34s} {value:,}" if isinstance(value, int) else f"  {key:34s} {value}")
        db.commit()
        print("\n  Recorded as observed performance, not as this marketplace's orders.\n")
        return 0
    finally:
        db.close()


if __name__ == "__main__":
    raise SystemExit(main())
