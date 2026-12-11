"""Catalogue ingestion from two real, licensed datasets.

DESIGN DECISION, stated because it is the honest crux of this pipeline
--------------------------------------------------------------------
Neither dataset contains both real product titles and multiple real sellers:

  * Online Retail II has real product descriptions and prices, but it is ONE
    UK retailer. It cannot supply a multi-seller network.
  * Olist has 3,095 real sellers with real order histories, but its product
    titles are not published - only anonymised ids, real categories and real
    physical attributes.

Combining them by assigning Online Retail II products to Olist sellers would
invent a seller-product relationship that exists in neither source. That is
fabrication even though both endpoints are real, so this pipeline does not do
it.

Instead each dataset becomes its own network participant, internally
consistent, with its own provenance:

  Participant A - "Online Retail II (UK gift retailer)": one seller, real
                  product descriptions and real prices.
  Participant B - "Olist marketplace (Brazil)": many sellers, each holding the
                  catalogue items they actually sold, with real categories,
                  real prices and real physical attributes but no title.

An Olist item is displayed by its category and attributes. No name is invented
for it.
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
from app.models.models import (  # noqa: E402
    Product,
    Seller,
    SourceType,
    TrustScore,
    User,
    UserRole,
    VerificationStatus,
)
from data_ingestion.common import (  # noqa: E402
    ALL_SOURCES,
    banner,
    download,
    record_source,
    validate_columns,
    write_metadata,
)

csv.field_size_limit(10_000_000)

# A participant account is an operational record, not a person: it holds no
# personal data from any dataset. Real customer identities are never imported.
PARTICIPANT_DOMAIN = "participant.ondc-academic.invalid"


def _participant_seller(db, *, key: str, business_name: str, category: str,
                        description: str, source) -> Seller:
    """Create or fetch the seller row that represents a network participant."""
    email = f"{key}@{PARTICIPANT_DOMAIN}"
    user = db.query(User).filter(User.email == email).first()
    if user is None:
        from app.auth.security import hash_password
        import secrets

        user = User(
            name=business_name,
            email=email,
            # No one signs in as a dataset. A random unusable secret is set so
            # the account cannot be accessed, rather than a shared demo password.
            password=hash_password(secrets.token_urlsafe(32)),
            role=UserRole.SELLER,
            is_active=True,
            is_demo=False,
            source_type=SourceType.PUBLIC_DATASET,
            source_name=source.name,
            source_url=source.url,
            source_license=source.license_name,
            retrieved_at=datetime.now(timezone.utc).replace(tzinfo=None),
        )
        db.add(user)
        db.flush()

    seller = db.query(Seller).filter(Seller.user_id == user.id).first()
    if seller is None:
        seller = Seller(user_id=user.id, business_name=business_name, category=category)
        db.add(seller)
        db.flush()
        db.add(TrustScore(seller_id=seller.id, score=50.0))

    seller.business_name = business_name
    seller.category = category
    seller.description = description
    seller.source_type = SourceType.PUBLIC_DATASET
    seller.source_name = source.name
    seller.source_id = key
    seller.source_url = source.url
    seller.source_license = source.license_name
    seller.retrieved_at = datetime.now(timezone.utc).replace(tzinfo=None)
    seller.is_demo = False
    # Nothing in a public dataset verifies a trader's identity, so no imported
    # participant is marked VERIFIED. Claiming otherwise would be unfounded.
    seller.verification_status = VerificationStatus.UNVERIFIED
    return seller


# --------------------------------------------------------------------------- #
# Participant A - UCI Online Retail II
# --------------------------------------------------------------------------- #
def ingest_online_retail(db, *, limit: int | None = None) -> dict:
    source = ALL_SOURCES["online_retail_ii"]
    path = download(source)
    validate_columns(path, source)

    seller = _participant_seller(
        db,
        key="online-retail-ii",
        business_name="Online Retail II (UK gift retailer, 2009-2011)",
        category="Gifts & Homeware",
        description=(
            "Catalogue from the UCI Online Retail II dataset: a real UK-based online "
            "gift retailer's transactions between 2009 and 2011. Prices and product "
            "descriptions are the dataset's own."
        ),
        source=source,
    )

    # --- read, clean, aggregate -------------------------------------------
    rows_in_source = 0
    skipped_cancelled = 0
    skipped_invalid = 0
    items: dict[str, dict] = {}

    with path.open(newline="", encoding="utf-8-sig", errors="replace") as fh:
        for row in csv.DictReader(fh):
            rows_in_source += 1
            invoice = (row.get("Invoice") or "").strip()
            code = (row.get("StockCode") or "").strip()
            description = (row.get("Description") or "").strip()

            # Cancellations (invoice starting with C) and negative quantities
            # are returns, not catalogue entries.
            if invoice.startswith("C"):
                skipped_cancelled += 1
                continue
            try:
                quantity = int(float(row.get("Quantity") or 0))
                price = float(row.get("Price") or 0)
            except ValueError:
                skipped_invalid += 1
                continue
            if not code or not description or quantity <= 0 or price <= 0:
                skipped_invalid += 1
                continue
            # Administrative codes in this dataset (POST, DOT, M, BANK CHARGES...)
            # are not products.
            if not any(ch.isdigit() for ch in code):
                skipped_invalid += 1
                continue

            item = items.setdefault(
                code,
                {"descriptions": defaultdict(int), "price_sum": 0.0, "price_n": 0,
                 "units": 0, "invoices": set()},
            )
            item["descriptions"][description.upper()] += 1
            item["price_sum"] += price
            item["price_n"] += 1
            item["units"] += quantity
            item["invoices"].add(invoice)

    if not items:
        raise RuntimeError("Online Retail II produced no catalogue rows - refusing to continue")

    ordered = sorted(items.items(), key=lambda kv: len(kv[1]["invoices"]), reverse=True)
    if limit:
        ordered = ordered[:limit]

    now = datetime.now(timezone.utc).replace(tzinfo=None)
    existing = {
        p.source_id: p
        for p in db.query(Product).filter(Product.seller_id == seller.id).all()
        if p.source_id
    }
    ingested = 0

    for code, item in ordered:
        # The dataset carries slightly different spellings of the same product;
        # the most frequent description is used, and nothing is rewritten.
        name = max(item["descriptions"].items(), key=lambda kv: kv[1])[0].title()
        mean_price = item["price_sum"] / max(1, item["price_n"])

        product = existing.get(code) or Product(seller_id=seller.id)
        product.name = name[:200]
        product.category = "Gifts & Homeware"
        product.price = round(mean_price, 2)
        product.currency = "GBP"
        # Stock is NOT in this dataset. Units sold over the period is a real,
        # explainable figure, used as an availability signal and labelled as
        # such in the UI rather than presented as live inventory.
        product.stock = min(int(item["units"]), 10_000)
        product.description = (
            f"Item {code} from the UCI Online Retail II dataset. "
            f"Sold in {len(item['invoices']):,} invoices between 2009 and 2011; "
            f"mean unit price {mean_price:,.2f} GBP as recorded in the dataset."
        )
        # No ratings exist in this dataset. Leaving them at zero is the honest
        # option; the UI shows "no ratings in source".
        product.rating = 0.0
        product.rating_count = 0
        product.image_url = None
        product.is_active = True
        product.is_demo = False
        product.source_type = SourceType.PUBLIC_DATASET
        product.source_name = source.name
        product.source_id = code
        product.source_url = source.url
        product.source_license = source.license_name
        product.retrieved_at = now
        if product.id is None:
            db.add(product)
        ingested += 1

    stats = {
        "rows_in_source": rows_in_source,
        "distinct_products_found": len(items),
        "products_ingested": ingested,
        "skipped_cancellation_rows": skipped_cancelled,
        "skipped_invalid_or_non_product_rows": skipped_invalid,
    }
    record_source(
        db, source, path=path, rows_in_source=rows_in_source, rows_ingested=ingested,
        preprocessing=(
            "Dropped cancellation invoices (Invoice starting with C), rows with "
            "non-positive quantity or price, and administrative stock codes with no "
            "digits (POST, DOT, BANK CHARGES...). Grouped the remaining rows by "
            "StockCode; took the most frequent description as the product name and the "
            "mean unit price as the price. No value was invented."
        ),
    )
    write_metadata(source, path, stats)
    return stats


# --------------------------------------------------------------------------- #
# Participant B - Olist
# --------------------------------------------------------------------------- #
def _load_category_translation() -> dict[str, str]:
    source = ALL_SOURCES["olist_category_translation"]
    path = download(source)
    validate_columns(path, source)
    mapping = {}
    with path.open(newline="", encoding="utf-8-sig", errors="replace") as fh:
        for row in csv.DictReader(fh):
            mapping[row["product_category_name"]] = row["product_category_name_english"]
    return mapping


def ingest_olist_catalogue(db, *, max_sellers: int = 60, max_items_per_seller: int = 12) -> dict:
    """Load real Olist sellers and the catalogue items they actually sold.

    `max_sellers` bounds the import so the demo database stays navigable. The
    sellers chosen are those with the most order items - a real ordering, not a
    sample invented for appearance.
    """
    sellers_src = ALL_SOURCES["olist_sellers"]
    items_src = ALL_SOURCES["olist_order_items"]
    products_src = ALL_SOURCES["olist_products"]

    sellers_path = download(sellers_src)
    items_path = download(items_src)
    products_path = download(products_src)
    for src, path in ((sellers_src, sellers_path), (items_src, items_path),
                      (products_src, products_path)):
        validate_columns(path, src)

    translation = _load_category_translation()

    # --- seller locations
    seller_rows: dict[str, dict] = {}
    with sellers_path.open(newline="", encoding="utf-8-sig", errors="replace") as fh:
        for row in csv.DictReader(fh):
            seller_rows[row["seller_id"]] = {
                "city": (row.get("seller_city") or "").strip().title(),
                "state": (row.get("seller_state") or "").strip().upper(),
            }

    # --- product attributes
    product_rows: dict[str, dict] = {}
    with products_path.open(newline="", encoding="utf-8-sig", errors="replace") as fh:
        for row in csv.DictReader(fh):
            product_rows[row["product_id"]] = {
                "category": translation.get(
                    (row.get("product_category_name") or "").strip(),
                    (row.get("product_category_name") or "").strip(),
                ),
                "weight_g": row.get("product_weight_g") or "",
                "length_cm": row.get("product_length_cm") or "",
                "height_cm": row.get("product_height_cm") or "",
                "width_cm": row.get("product_width_cm") or "",
                "photos": row.get("product_photos_qty") or "",
            }

    # --- what each seller actually sold
    rows_in_source = 0
    by_seller: dict[str, dict[str, dict]] = defaultdict(dict)
    with items_path.open(newline="", encoding="utf-8-sig", errors="replace") as fh:
        for row in csv.DictReader(fh):
            rows_in_source += 1
            seller_id = row.get("seller_id")
            product_id = row.get("product_id")
            if not seller_id or not product_id or seller_id not in seller_rows:
                continue
            try:
                price = float(row.get("price") or 0)
            except ValueError:
                continue
            if price <= 0:
                continue
            entry = by_seller[seller_id].setdefault(
                product_id, {"price_sum": 0.0, "n": 0, "orders": set()}
            )
            entry["price_sum"] += price
            entry["n"] += 1
            entry["orders"].add(row.get("order_id"))

    ranked = sorted(
        by_seller.items(),
        key=lambda kv: sum(e["n"] for e in kv[1].values()),
        reverse=True,
    )[:max_sellers]

    now = datetime.now(timezone.utc).replace(tzinfo=None)
    sellers_created = 0
    items_ingested = 0

    for seller_id, catalogue in ranked:
        location = seller_rows[seller_id]
        top_category = max(
            (
                (product_rows.get(pid, {}).get("category") or "Uncategorised", e["n"])
                for pid, e in catalogue.items()
            ),
            key=lambda kv: kv[1],
        )[0]
        pretty_category = top_category.replace("_", " ").title()

        seller = _participant_seller(
            db,
            key=f"olist-{seller_id}",
            # The dataset anonymises traders, so the identifier IS the name.
            # Inventing a business name would be fabrication.
            business_name=f"Olist Seller {seller_id[:8]}",
            category=pretty_category,
            description=(
                f"Seller {seller_id} from the Olist Brazilian E-Commerce public dataset. "
                f"Located in {location['city']}, {location['state']}. "
                "Trader identity is anonymised by the publisher; this record is the "
                "dataset's seller, not a named business."
            ),
            source=sellers_src,
        )
        seller.source_id = seller_id
        sellers_created += 1

        existing = {
            p.source_id: p
            for p in db.query(Product).filter(Product.seller_id == seller.id).all()
            if p.source_id
        }

        top_items = sorted(catalogue.items(), key=lambda kv: kv[1]["n"], reverse=True)
        for product_id, entry in top_items[:max_items_per_seller]:
            attrs = product_rows.get(product_id, {})
            category = (attrs.get("category") or "uncategorised").replace("_", " ").title()
            mean_price = entry["price_sum"] / max(1, entry["n"])

            dimensions = ""
            if attrs.get("length_cm") and attrs.get("height_cm") and attrs.get("width_cm"):
                dimensions = (
                    f" Dimensions {attrs['length_cm']}x{attrs['height_cm']}x"
                    f"{attrs['width_cm']} cm"
                )
            weight = f", weight {attrs['weight_g']} g" if attrs.get("weight_g") else ""

            product = existing.get(product_id) or Product(seller_id=seller.id)
            # No product title exists in this dataset. The item is identified by
            # its real category and its real id - nothing is invented.
            product.name = f"{category} item {product_id[:8]}"
            product.category = category
            product.price = round(mean_price, 2)
            product.currency = "BRL"
            product.stock = len(entry["orders"])
            product.description = (
                f"Catalogue item {product_id} sold by this seller in the Olist dataset. "
                f"Appears in {len(entry['orders']):,} orders; mean item price "
                f"{mean_price:,.2f} BRL.{dimensions}{weight}. "
                "Product titles are not published in this dataset."
            )
            product.rating = 0.0        # review scores are per ORDER, not per product
            product.rating_count = 0
            product.image_url = None
            product.is_active = True
            product.is_demo = False
            product.source_type = SourceType.PUBLIC_DATASET
            product.source_name = products_src.name
            product.source_id = product_id
            product.source_url = products_src.url
            product.source_license = products_src.license_name
            product.retrieved_at = now
            if product.id is None:
                db.add(product)
            items_ingested += 1

    stats = {
        "order_item_rows_in_source": rows_in_source,
        "sellers_available_in_source": len(by_seller),
        "sellers_ingested": sellers_created,
        "catalogue_items_ingested": items_ingested,
        "selection_rule": "sellers ranked by number of real order items, descending",
    }
    record_source(
        db, sellers_src, path=sellers_path, rows_in_source=len(seller_rows),
        rows_ingested=sellers_created,
        preprocessing=(
            f"Ranked sellers by their real order-item count and imported the top "
            f"{max_sellers}. Seller city and state are the dataset's own; trader "
            "identities are anonymised by the publisher, so the seller id is used as "
            "the display name."
        ),
    )
    record_source(
        db, products_src, path=products_path, rows_in_source=len(product_rows),
        rows_ingested=items_ingested,
        preprocessing=(
            f"For each imported seller, took their {max_items_per_seller} most-sold "
            "products. Price is the mean real item price; 'stock' is the number of real "
            "orders the item appeared in. No product titles exist in the source, so "
            "items are labelled by category and id."
        ),
    )
    write_metadata(sellers_src, sellers_path, stats)
    return stats


def main() -> int:
    parser = argparse.ArgumentParser(description="Ingest real product catalogues.")
    parser.add_argument("--retail-limit", type=int, default=400,
                        help="max distinct Online Retail II products (default 400)")
    parser.add_argument("--olist-sellers", type=int, default=60)
    parser.add_argument("--olist-items", type=int, default=12)
    args = parser.parse_args()

    init_db()
    db = SessionLocal()
    try:
        banner("Participant A - UCI Online Retail II (CC BY 4.0)")
        retail_stats = ingest_online_retail(db, limit=args.retail_limit)
        for k, v in retail_stats.items():
            print(f"  {k:42s} {v:,}" if isinstance(v, int) else f"  {k:42s} {v}")

        banner("Participant B - Olist Brazilian E-Commerce (CC BY-NC-SA 4.0)")
        olist_stats = ingest_olist_catalogue(
            db, max_sellers=args.olist_sellers, max_items_per_seller=args.olist_items
        )
        for k, v in olist_stats.items():
            print(f"  {k:42s} {v:,}" if isinstance(v, int) else f"  {k:42s} {v}")

        db.commit()
        print("\n  Catalogue ingestion complete. Every row carries its source.\n")
        return 0
    finally:
        db.close()


if __name__ == "__main__":
    raise SystemExit(main())
