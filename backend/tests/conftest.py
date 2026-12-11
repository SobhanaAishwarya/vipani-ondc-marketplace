"""Pytest fixtures.

Every test runs against a throwaway SQLite database in a temp directory, so the
suite never touches the development database and tests cannot leak state into
one another.
"""
from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path

import pytest

BACKEND_DIR = Path(__file__).resolve().parents[1]
ROOT_DIR = BACKEND_DIR.parent
sys.path.insert(0, str(BACKEND_DIR))

# Point the app at a temporary database BEFORE any app module is imported,
# because the engine is created at import time.
_TMP = tempfile.mkdtemp(prefix="ondc-tests-")
os.environ["DATABASE_URL"] = f"sqlite:///{Path(_TMP, 'test.db').as_posix()}"
os.environ["JWT_SECRET"] = "test-secret"
os.environ["BLOCKCHAIN_NETWORK"] = "ganache"
# Tests must never depend on a running chain; the app is designed to degrade.
os.environ.setdefault("GANACHE_RPC_URL", "http://127.0.0.1:8545")

from fastapi.testclient import TestClient  # noqa: E402

from app.database.session import Base, SessionLocal, engine  # noqa: E402
from app.models.models import (  # noqa: E402
    Product,
    Seller,
    TrustScore,
    User,
    UserRole,
    VerificationStatus,
)
from app.auth.security import hash_password  # noqa: E402
from main import app  # noqa: E402

PASSWORD = "TestPass@123"


@pytest.fixture(scope="session", autouse=True)
def _schema():
    Base.metadata.drop_all(bind=engine)
    Base.metadata.create_all(bind=engine)
    yield
    Base.metadata.drop_all(bind=engine)


@pytest.fixture(scope="session")
def client():
    with TestClient(app) as c:
        yield c


@pytest.fixture(autouse=True)
def _reset_auth_throttle():
    """Auth throttling is process-wide state; clear it between tests so one
    test's login attempts cannot throttle the next."""
    from app.auth.ratelimit import reset_all

    reset_all()
    yield
    reset_all()


@pytest.fixture(scope="session")
def db():
    session = SessionLocal()
    yield session
    session.close()


@pytest.fixture(scope="session")
def seeded(db):
    """A minimal but realistic marketplace: one admin, one buyer, two sellers."""
    admin = User(
        name="Test Admin", email="admin@ondctest.in",
        password=hash_password(PASSWORD), role=UserRole.ADMIN,
    )
    buyer = User(
        name="Test Buyer", email="buyer@ondctest.in",
        password=hash_password(PASSWORD), role=UserRole.BUYER,
        wallet_address="0x" + "11" * 20,
    )
    seller_user = User(
        name="Test Seller", email="seller@ondctest.in",
        password=hash_password(PASSWORD), role=UserRole.SELLER,
        wallet_address="0x" + "22" * 20,
    )
    other_user = User(
        name="Other Seller", email="seller2@ondctest.in",
        password=hash_password(PASSWORD), role=UserRole.SELLER,
    )
    db.add_all([admin, buyer, seller_user, other_user])
    db.flush()

    seller = Seller(
        user_id=seller_user.id, business_name="Test Electronics",
        category="Electronics", verification_status=VerificationStatus.VERIFIED,
        trust_score=72.0,
    )
    other = Seller(
        user_id=other_user.id, business_name="Other Shop",
        category="Books", verification_status=VerificationStatus.UNVERIFIED,
        trust_score=50.0,
    )
    db.add_all([seller, other])
    db.flush()
    db.add_all([
        TrustScore(seller_id=seller.id, score=72.0),
        TrustScore(seller_id=other.id, score=50.0),
    ])

    products = [
        Product(seller_id=seller.id, name="Test Wireless Earbuds",
                description="Bluetooth earbuds for testing", category="Electronics",
                price=2499.0, stock=50, rating=4.4, rating_count=120),
        Product(seller_id=seller.id, name="Test Power Bank",
                description="20000 mAh power bank", category="Electronics",
                price=1799.0, stock=30, rating=4.1, rating_count=64),
        Product(seller_id=other.id, name="Test Novel",
                description="A paperback novel", category="Books",
                price=349.0, stock=100, rating=4.8, rating_count=210),
    ]
    db.add_all(products)
    db.commit()

    return {
        "admin_id": admin.id, "buyer_id": buyer.id,
        "seller_id": seller.id, "seller_user_id": seller_user.id,
        "other_seller_id": other.id,
        "product_ids": [p.id for p in products],
    }


def _token(client, email):
    response = client.post("/api/auth/login", json={"email": email, "password": PASSWORD})
    assert response.status_code == 200, response.text
    return response.json()["access_token"]


@pytest.fixture(scope="session")
def buyer_token(client, seeded):
    return _token(client, "buyer@ondctest.in")


@pytest.fixture(scope="session")
def seller_token(client, seeded):
    return _token(client, "seller@ondctest.in")


@pytest.fixture(scope="session")
def admin_token(client, seeded):
    return _token(client, "admin@ondctest.in")


def auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}
