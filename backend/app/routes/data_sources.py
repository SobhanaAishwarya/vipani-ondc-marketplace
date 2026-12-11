"""Public provenance endpoints.

Every dataset this system ingested is recorded in `data_sources` at ingestion
time, together with the SHA-256 of the exact file that was read, its row counts
and the preprocessing applied to it. This router publishes that record.

It is deliberately unauthenticated and read-only. The claim being made by this
project is that its catalogue and its trust signals come from real, licensed,
traceable data; a claim like that is only worth anything if anyone looking at
the system can check it without being given an account.

The summary endpoint additionally reports how many rows in the live database
are real, how many are demo and how many were produced by using the
application, because "we used real data" is a statement about proportions, not
about the presence of one dataset somewhere.
"""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import func
from sqlalchemy.orm import Session

from app.database.session import get_db
from app.models.models import (
    DataSource,
    Dispute,
    Order,
    Product,
    Seller,
    SourceType,
    Transaction,
    User,
)
from app.schemas.schemas import DataSourceOut

router = APIRouter(prefix="/api/data-sources", tags=["provenance"])


def _breakdown(db: Session, model) -> dict[str, int]:
    """Count rows of one table by where they came from."""
    rows = (
        db.query(model.source_type, func.count(model.id))
        .group_by(model.source_type)
        .all()
    )
    counts = {st.value: 0 for st in SourceType}
    for source_type, count in rows:
        key = source_type.value if hasattr(source_type, "value") else str(source_type)
        counts[key] = counts.get(key, 0) + int(count)
    counts["total"] = sum(v for k, v in counts.items() if k != "total")
    return counts


@router.get("", response_model=list[DataSourceOut])
def list_data_sources(db: Session = Depends(get_db)) -> list[DataSourceOut]:
    """Every external dataset ingested, with licence, checksum and row counts."""
    rows = db.query(DataSource).order_by(DataSource.name, DataSource.component).all()
    return [DataSourceOut.model_validate(r) for r in rows]


@router.get("/summary")
def provenance_summary(db: Session = Depends(get_db)) -> dict:
    """How much of what is in this database is real, demo, or locally produced.

    `live_activity` counts rows that exist only because somebody used the
    running application. They are real events of this system, but they are not
    dataset rows, and they start at zero on a fresh install. That is the honest
    state of a prototype that has not been used yet, and it is reported rather
    than filled in.
    """
    sources = db.query(DataSource).all()
    return {
        "datasets": [
            {
                "name": s.name,
                "provider": s.provider,
                "license": s.license_name,
                "license_url": s.license_url,
                "url": s.url,
                "component": s.component,
                "rows_in_source": s.rows_in_source,
                "rows_ingested": s.rows_ingested,
                "file_sha256": s.file_sha256,
                "retrieved_at": s.retrieved_at,
            }
            for s in sources
        ],
        "records": {
            "products": _breakdown(db, Product),
            "sellers": _breakdown(db, Seller),
            "users": _breakdown(db, User),
        },
        "live_activity": {
            "orders": db.query(func.count(Order.id)).scalar() or 0,
            "disputes": db.query(func.count(Dispute.id)).scalar() or 0,
            "blockchain_transactions": db.query(func.count(Transaction.id)).scalar() or 0,
        },
        "notes": [
            "PUBLIC_DATASET rows were ingested from the datasets listed above; "
            "each carries its own source_id back to the source row.",
            "DEMO rows are the small set of labelled test accounts and listings "
            "created by backend/scripts/seed.py so the flows can be exercised.",
            "LIVE_APP rows (orders, disputes, blockchain records) exist only "
            "because the running application was used. Nothing is pre-populated.",
            "No row in this database was generated to stand in for data that "
            "could not be obtained.",
        ],
    }


@router.get("/{source_id}", response_model=DataSourceOut)
def get_data_source(source_id: int, db: Session = Depends(get_db)) -> DataSourceOut:
    row = db.get(DataSource, source_id)
    if row is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Data source not found")
    return DataSourceOut.model_validate(row)
