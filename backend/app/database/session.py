"""SQLAlchemy engine / session factory.

Works unchanged against SQLite (development) and PostgreSQL / MySQL (production)
because the dialect is selected from the DATABASE_URL environment variable.
"""
from __future__ import annotations

from collections.abc import Generator

from sqlalchemy import create_engine
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker

from app.config import settings


class Base(DeclarativeBase):
    """Declarative base for every ORM model."""


def _engine_kwargs() -> dict:
    url = settings.DATABASE_URL
    if url.startswith("sqlite"):
        # check_same_thread=False is required because FastAPI serves requests
        # from a threadpool; SQLite would otherwise reject cross-thread use.
        return {"connect_args": {"check_same_thread": False}, "future": True}
    # Server-class databases benefit from pre-ping to survive idle disconnects.
    return {"pool_pre_ping": True, "pool_recycle": 1800, "future": True}


engine = create_engine(settings.DATABASE_URL, **_engine_kwargs())

SessionLocal = sessionmaker(bind=engine, autoflush=False, autocommit=False, future=True)


def get_db() -> Generator[Session, None, None]:
    """FastAPI dependency yielding a scoped database session."""
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


def init_db() -> None:
    """Create all tables. Safe to call repeatedly."""
    from app.models import models  # noqa: F401  (registers the mappers)

    Base.metadata.create_all(bind=engine)
