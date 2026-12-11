"""Shared machinery for every ingestion pipeline.

The pipeline is always the same shape, and every stage is explicit so that a
reader can check what happened to the data:

    REAL SOURCE -> download (cached, checksummed)
                -> validate schema
                -> clean
                -> normalise
                -> load into the database with provenance
                -> record the run in `data_sources`

Rules this module enforces:

  * Nothing is invented. A pipeline that cannot obtain its source fails loudly
    rather than substituting generated rows.
  * Every file is checksummed, so a result can be tied to the exact bytes that
    produced it.
  * Every dataset carries its licence and citation from the declaration below
    into the database, so provenance cannot be lost between here and the UI.
"""
from __future__ import annotations

import hashlib
import sys
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
DATA_DIR = ROOT / "data"
RAW_DIR = DATA_DIR / "raw"
PROCESSED_DIR = DATA_DIR / "processed"
EXTERNAL_DIR = DATA_DIR / "external"
METADATA_DIR = DATA_DIR / "metadata"

for _d in (RAW_DIR, PROCESSED_DIR, EXTERNAL_DIR, METADATA_DIR):
    _d.mkdir(parents=True, exist_ok=True)


@dataclass(frozen=True)
class DatasetSource:
    """A declaration of one external dataset. This is the provenance record."""

    key: str
    name: str
    provider: str
    url: str
    license_name: str
    license_url: str | None
    citation: str | None
    component: str           # which part of the project it feeds
    limitations: str         # stated up front, not discovered later
    filename: str
    expected_columns: tuple[str, ...] = field(default=())
    expected_rows: int | None = None

    @property
    def raw_path(self) -> Path:
        return RAW_DIR / self.filename


# --------------------------------------------------------------------------- #
# Declared sources. Licences verified against the publisher's own page; see
# docs/DATASETS.md for the full record and the verification notes.
# --------------------------------------------------------------------------- #
ONLINE_RETAIL_II = DatasetSource(
    key="online_retail_ii",
    name="UCI Online Retail II",
    provider="UCI Machine Learning Repository (donated by Dr Daqing Chen, London South Bank University)",
    # UCI itself is unreachable from some networks; this mirror serves the
    # identical file and the row count is verified after download.
    url="https://raw.githubusercontent.com/nimaaref/RetailCustomerAnalysis/master/online_retail_II.csv",
    license_name="CC BY 4.0",
    license_url="https://creativecommons.org/licenses/by/4.0/",
    citation=(
        "Chen, D. (2012). Online Retail II [Dataset]. UCI Machine Learning "
        "Repository. https://doi.org/10.24432/C5CG6D"
    ),
    component="Product catalogue (one network participant) and real user-item interactions",
    limitations=(
        "A single UK online gift retailer, 2009-2011, so it models ONE seller, not a "
        "multi-seller network. No ratings, no images, no seller identities. Customer "
        "IDs are anonymous integers and roughly 22% of rows have none; those rows are "
        "usable for the catalogue but not for interactions."
    ),
    filename="online_retail_II.csv",
    expected_columns=(
        "Invoice", "StockCode", "Description", "Quantity",
        "InvoiceDate", "Price", "Customer ID", "Country",
    ),
    expected_rows=1_067_371,
)

OLIST_BASE = (
    "https://raw.githubusercontent.com/spdrio/"
    "Brazilian-E-Commerce-Public-Dataset-by-Olist/master/files"
)


def _olist(key: str, filename: str, component: str, columns: tuple[str, ...],
           rows: int | None) -> DatasetSource:
    return DatasetSource(
        key=key,
        name=f"Olist Brazilian E-Commerce ({filename})",
        provider="Olist Store (published on Kaggle as olistbr/brazilian-ecommerce)",
        url=f"{OLIST_BASE}/{filename}",
        license_name="CC BY-NC-SA 4.0 (non-commercial)",
        license_url="https://creativecommons.org/licenses/by-nc-sa/4.0/",
        citation="Olist and André Sionek (2018). Brazilian E-Commerce Public Dataset by Olist. Kaggle.",
        component=component,
        limitations=(
            "Seller and product identifiers are anonymised hashes and product titles are "
            "not published, so catalogue items carry a category and real attributes but no "
            "product name. Brazilian marketplace, 2016-2018. Non-commercial licence."
        ),
        filename=filename,
        expected_columns=columns,
        expected_rows=rows,
    )


OLIST_SELLERS = _olist(
    "olist_sellers", "olist_sellers_dataset.csv",
    "Seller network participants",
    ("seller_id", "seller_zip_code_prefix", "seller_city", "seller_state"), 3_095,
)
OLIST_ORDERS = _olist(
    "olist_orders", "olist_orders_dataset.csv",
    "Seller performance (delivery outcomes) for trust scoring",
    ("order_id", "customer_id", "order_status", "order_purchase_timestamp",
     "order_approved_at", "order_delivered_carrier_date",
     "order_delivered_customer_date", "order_estimated_delivery_date"), 99_441,
)
OLIST_ORDER_ITEMS = _olist(
    "olist_order_items", "olist_order_items_dataset.csv",
    "Catalogue items and seller-order linkage",
    ("order_id", "order_item_id", "product_id", "seller_id",
     "shipping_limit_date", "price", "freight_value"), 112_650,
)
OLIST_PRODUCTS = _olist(
    "olist_products", "olist_products_dataset.csv",
    "Catalogue item attributes",
    ("product_id", "product_category_name"), 32_951,
)
OLIST_CUSTOMERS = _olist(
    "olist_customers", "olist_customers_dataset.csv",
    "Buyer identity for order-risk history features",
    ("customer_id", "customer_unique_id", "customer_zip_code_prefix",
     "customer_city", "customer_state"), 99_441,
)
OLIST_REVIEWS = _olist(
    "olist_reviews", "olist_order_reviews_dataset.csv",
    "Real customer review scores for trust scoring",
    ("review_id", "order_id", "review_score"), None,
)
OLIST_CATEGORY_NAMES = _olist(
    "olist_category_translation", "product_category_name_translation.csv",
    "Category names in English",
    ("product_category_name", "product_category_name_english"), 71,
)

ALL_SOURCES = {
    s.key: s
    for s in (
        ONLINE_RETAIL_II, OLIST_SELLERS, OLIST_ORDERS, OLIST_ORDER_ITEMS,
        OLIST_PRODUCTS, OLIST_CUSTOMERS, OLIST_REVIEWS, OLIST_CATEGORY_NAMES,
    )
}


# --------------------------------------------------------------------------- #
# Download + verification
# --------------------------------------------------------------------------- #
def sha256_of(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def download(source: DatasetSource, *, force: bool = False) -> Path:
    """Fetch the dataset, or reuse the cached copy.

    Raises on failure. A pipeline that cannot reach its source must stop, not
    fall back to anything generated.
    """
    target = source.raw_path
    if target.exists() and not force:
        print(f"  cached    {source.name}  ({target.stat().st_size:,} bytes)")
        return target

    print(f"  fetching  {source.name}\n            {source.url}")
    try:
        with urllib.request.urlopen(source.url, timeout=300) as response:
            payload = response.read()
    except (urllib.error.URLError, TimeoutError) as exc:
        raise RuntimeError(
            f"Could not download {source.name} from {source.url}: {exc}\n"
            "No data is generated to stand in for a missing dataset. Fix the "
            "network access or download the file manually to "
            f"{target} and re-run."
        ) from exc

    target.write_bytes(payload)
    print(f"  saved     {target}  ({len(payload):,} bytes)")
    return target


def validate_columns(path: Path, source: DatasetSource) -> list[str]:
    """Check the header matches what the pipeline was written against."""
    import csv

    with path.open(newline="", encoding="utf-8-sig", errors="replace") as fh:
        header = next(csv.reader(fh))
    header = [h.strip().lstrip("﻿").strip('"') for h in header]

    missing = [c for c in source.expected_columns if c not in header]
    if missing:
        raise RuntimeError(
            f"{source.name}: expected column(s) {missing} are absent. "
            f"Header found: {header}. The source layout has changed - update the "
            "pipeline rather than guessing at the mapping."
        )
    return header


def record_source(db, source: DatasetSource, *, path: Path, rows_in_source: int,
                  rows_ingested: int, preprocessing: str, is_live: bool = False):
    """Write (or refresh) the audit row for this ingestion run."""
    from app.models.models import DataSource, SourceType

    existing = (
        db.query(DataSource)
        .filter(DataSource.name == source.name, DataSource.component == source.component)
        .first()
    )
    row = existing or DataSource(name=source.name, component=source.component)
    row.provider = source.provider
    row.source_type = SourceType.OFFICIAL_API if is_live else SourceType.PUBLIC_DATASET
    row.url = source.url
    row.license_name = source.license_name
    row.license_url = source.license_url
    row.citation = source.citation
    row.retrieved_at = datetime.now(timezone.utc).replace(tzinfo=None)
    row.file_sha256 = sha256_of(path)
    row.file_bytes = path.stat().st_size
    row.rows_in_source = rows_in_source
    row.rows_ingested = rows_ingested
    row.preprocessing = preprocessing
    row.limitations = source.limitations
    row.is_live = is_live
    if existing is None:
        db.add(row)
    return row


def write_metadata(source: DatasetSource, path: Path, stats: dict) -> Path:
    """A standalone JSON manifest per dataset, so provenance survives outside
    the database too."""
    import json

    out = METADATA_DIR / f"{source.key}.json"
    out.write_text(
        json.dumps(
            {
                "dataset": source.name,
                "provider": source.provider,
                "url": source.url,
                "license": source.license_name,
                "license_url": source.license_url,
                "citation": source.citation,
                "component": source.component,
                "limitations": source.limitations,
                "retrieved_at": datetime.now(timezone.utc).isoformat(),
                "file": str(path.relative_to(ROOT)),
                "file_sha256": sha256_of(path),
                "file_bytes": path.stat().st_size,
                **stats,
            },
            indent=2,
        ),
        encoding="utf-8",
    )
    return out


def banner(title: str) -> None:
    print("\n" + "=" * 76)
    print(f"  {title}")
    print("=" * 76)


def die(message: str) -> None:
    print(f"\nERROR: {message}", file=sys.stderr)
    raise SystemExit(1)
