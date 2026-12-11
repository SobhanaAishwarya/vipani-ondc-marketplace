"""Prepare the database: real data by ingestion, plus a minimal demo layer.

WHAT CHANGED IN PHASE 3
=======================
This script used to generate the entire marketplace: 130 invented products, 20
invented sellers, 240 invented orders, 20 invented disputes and 720 invented
recommendation impressions whose click-through rate was a hard-coded coin flip.
None of that was real, and dashboards built on it reported invented activity as
if it were the platform's own.

It is gone. What remains is:

  * REAL DATA  - the catalogue, the network participants and their observed
    delivery performance come from two public, licensed datasets through
    `backend/data_ingestion/`. Every row carries its source.

  * DEMO DATA  - a small number of clearly-labelled accounts so that a person
    can sign in and exercise the flows, plus ONE local test seller with a
    wallet so the escrow path can be demonstrated end to end. Every one of
    these rows is written with `is_demo = True` and `source_type = DEMO`.

  * LIVE DATA  - orders, disputes and blockchain records are created only by
    real actions in the running application. Nothing is pre-populated. Pages
    with no activity yet show an empty state, which is the honest result.

Run:  python backend/scripts/seed.py --reset       rebuild, then ingest
      python backend/scripts/seed.py --no-ingest   demo accounts only
"""
from __future__ import annotations

import argparse
import secrets
import sys
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND_DIR))

from eth_account import Account  # noqa: E402
from sqlalchemy.orm import Session  # noqa: E402

from app.auth.security import hash_password  # noqa: E402
from app.database.session import Base, SessionLocal, engine, init_db  # noqa: E402
from app.models.models import (  # noqa: E402
    Product,
    Seller,
    SourceType,
    TrustScore,
    User,
    UserRole,
    VerificationStatus,
)
from app.services.trust_service import NEUTRAL_START, recalculate_seller_trust  # noqa: E402

DEMO_PASSWORD = "Demo@1234"

# Demo buyer accounts. Kept small deliberately: they exist so someone can sign
# in, not to make a user count look impressive.
DEMO_BUYERS = [
    ("Demo Buyer One", "buyer1@ondcdemo.in"),
    ("Demo Buyer Two", "buyer2@ondcdemo.in"),
]

# One local test seller, with a key, so the escrow and dispute flows can be
# demonstrated without a dataset seller (dataset sellers are anonymised and have
# no wallet - inventing one for them would misrepresent the dataset).
TEST_SELLER_EMAIL = "seller1@ondcdemo.in"


def reset_database() -> None:
    print("Dropping all tables ...")
    Base.metadata.drop_all(bind=engine)
    Base.metadata.create_all(bind=engine)
    print("Schema recreated.")


def _demo_user(db: Session, *, name: str, email: str, role: UserRole,
               wallet: str | None = None) -> User:
    user = db.query(User).filter(User.email == email).first()
    if user is None:
        user = User(email=email)
        db.add(user)
    user.name = name
    user.password = hash_password(DEMO_PASSWORD)
    user.role = role
    user.wallet_address = wallet
    user.is_active = True
    user.is_demo = True
    user.source_type = SourceType.DEMO
    user.source_name = "Demo account created by seed.py"
    db.flush()
    return user


def create_demo_accounts(db: Session) -> dict:
    """Accounts only. No orders, no disputes, no interaction history."""
    admin = _demo_user(
        db, name="Platform Administrator", email="admin@ondcdemo.in", role=UserRole.ADMIN
    )
    buyers = [
        _demo_user(db, name=name, email=email, role=UserRole.BUYER)
        for name, email in DEMO_BUYERS
    ]

    # A real keypair, generated locally for this test seller. It is a DEMO
    # credential: it holds nothing, it is regenerated on every reseed, and it
    # exists so the escrow contract has a payable counterparty on a local chain.
    test_key = Account.create()
    seller_user = _demo_user(
        db,
        name="Local Test Seller",
        email=TEST_SELLER_EMAIL,
        role=UserRole.SELLER,
        wallet=test_key.address,
    )

    seller = db.query(Seller).filter(Seller.user_id == seller_user.id).first()
    if seller is None:
        seller = Seller(
            user_id=seller_user.id,
            business_name="Local Test Seller (DEMO)",
            category="Test",
        )
        db.add(seller)
        db.flush()
        db.add(TrustScore(seller_id=seller.id, score=NEUTRAL_START))
    seller.business_name = "Local Test Seller (DEMO)"
    seller.category = "Test"
    seller.description = (
        "A local test participant, created by seed.py so the escrow, delivery and "
        "dispute flows can be exercised on a local chain. Not a real business and "
        "not from any dataset."
    )
    seller.verification_status = VerificationStatus.PENDING
    seller.is_demo = True
    seller.source_type = SourceType.DEMO
    seller.source_name = "Demo seller created by seed.py"
    db.flush()

    # Two obviously-labelled test listings. These are the only products in the
    # database that are not from a public dataset.
    test_products = [
        ("TEST LISTING - Escrow demo item A", "Test", 499.0, 25),
        ("TEST LISTING - Escrow demo item B", "Test", 1299.0, 10),
    ]
    for name, category, price, stock in test_products:
        product = (
            db.query(Product)
            .filter(Product.seller_id == seller.id, Product.name == name)
            .first()
        )
        if product is None:
            product = Product(seller_id=seller.id, name=name)
            db.add(product)
        product.category = category
        product.price = price
        product.stock = stock
        product.description = (
            "DEMO listing created by seed.py for testing the payment and dispute "
            "flows. Not a real product and not from any dataset."
        )
        product.rating = 0.0
        product.rating_count = 0
        product.is_active = True
        product.is_demo = True
        product.source_type = SourceType.DEMO
        product.source_name = "Demo listing created by seed.py"

    db.commit()
    return {
        "admin": admin.email,
        "buyers": [b.email for b in buyers],
        "test_seller": seller_user.email,
        "test_seller_wallet": test_key.address,
        "test_seller_private_key": test_key.key.hex(),
    }


def run_ingestion(db: Session) -> dict:
    """Load the real catalogue and the real seller performance."""
    from data_ingestion.product_ingestion import ingest_olist_catalogue, ingest_online_retail
    from data_ingestion.seller_performance_ingestion import ingest as ingest_performance

    retail = ingest_online_retail(db)
    olist = ingest_olist_catalogue(db)
    db.commit()
    performance = ingest_performance(db)
    db.commit()
    return {"retail": retail, "olist": olist, "performance": performance}


def refresh_all_trust_scores(db: Session) -> int:
    """Recompute every seller's trust score from its observed performance.

    `push_onchain=False`: seeding must not depend on a running chain, and a
    score is published when the seller is next involved in an on-chain write.
    """
    sellers = db.query(Seller).all()
    for seller in sellers:
        recalculate_seller_trust(db, seller.id, push_onchain=False)
    return len(sellers)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--reset", action="store_true", help="drop and rebuild the schema")
    parser.add_argument("--no-ingest", action="store_true",
                        help="demo accounts only; skip the real-data pipelines")
    args = parser.parse_args()

    if args.reset:
        reset_database()
    init_db()

    db = SessionLocal()
    try:
        print("\nCreating demo accounts (clearly labelled, no invented history) ...")
        accounts = create_demo_accounts(db)

        counts = {}
        if not args.no_ingest:
            print("\nIngesting real data ...")
            try:
                run_ingestion(db)
            except RuntimeError as exc:
                # A missing dataset is a hard stop, not a licence to generate.
                print(f"\nIngestion failed: {exc}")
                print("The database keeps the demo accounts only; no data was invented.")
                return 1
            counts["sellers"] = db.query(Seller).count()
            counts["products"] = db.query(Product).count()
            print("\nRecomputing trust scores from observed performance ...")
            refreshed = refresh_all_trust_scores(db)
            db.commit()
            counts["trust_scores"] = refreshed

        print("\n" + "=" * 76)
        print("  DEMO LOGINS   (password for every demo account: " + DEMO_PASSWORD + ")")
        print("=" * 76)
        print(f"  Admin  : {accounts['admin']}")
        for email in accounts["buyers"]:
            print(f"  Buyer  : {email}")
        print(f"  Seller : {accounts['test_seller']}   (local test seller)")
        print("=" * 76)
        if counts:
            print(f"  Sellers in catalogue : {counts['sellers']:,}   "
                  f"(1 demo + dataset participants)")
            print(f"  Products             : {counts['products']:,}")
            print(f"  Trust scores         : {counts['trust_scores']:,} recomputed")
        print("=" * 76)
        print("""
  WHAT IS IN THIS DATABASE
    REAL   catalogue, participants and delivery performance, from UCI Online
           Retail II (CC BY 4.0) and Olist (CC BY-NC-SA 4.0). Every row carries
           its source; see /api/data-sources and docs/DATASETS.md.
    DEMO   the accounts above and two TEST LISTING products, all flagged
           is_demo and labelled in the interface.
    LIVE   orders, disputes and blockchain records - created only by real use
           of the application. Nothing is pre-populated, so those pages start
           empty by design.
""")
        return 0
    finally:
        db.close()


if __name__ == "__main__":
    raise SystemExit(main())
