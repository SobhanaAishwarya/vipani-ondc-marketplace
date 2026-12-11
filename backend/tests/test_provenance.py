"""Provenance: every record says where it came from, and the claim is checkable.

The point of these tests is not that a field exists. It is that the system
cannot quietly stop telling the truth about its data: that a dataset row is
marked as coming from a dataset, that a demo row is marked as demo, that an
imported price keeps the currency it was recorded in, that imported seller
behaviour is reported as observed rather than as this platform's own trade, and
that the public provenance endpoint reports the same thing the database holds.
"""
from __future__ import annotations

from datetime import datetime

import pytest

from app.models.models import (
    DataSource,
    Product,
    Seller,
    SellerPerformance,
    SourceType,
    TrustScore,
    User,
    UserRole,
)
from app.services.trust_service import recalculate_seller_trust
from conftest import PASSWORD, auth
from app.auth.security import hash_password


@pytest.fixture(scope="module")
def imported(db):
    """A participant of each kind: one imported from a dataset, one demo."""
    user = User(
        name="Imported Participant", email="imported@ondctest.in",
        password=hash_password(PASSWORD), role=UserRole.SELLER,
        source_type=SourceType.PUBLIC_DATASET, source_name="Test Dataset",
        source_id="seller-abc", is_demo=False,
    )
    demo_user = User(
        name="Demo Participant", email="demoseller@ondctest.in",
        password=hash_password(PASSWORD), role=UserRole.SELLER,
        source_type=SourceType.DEMO, is_demo=True,
    )
    db.add_all([user, demo_user])
    db.flush()

    seller = Seller(
        user_id=user.id, business_name="Imported Shop", category="Imported",
        source_type=SourceType.PUBLIC_DATASET, source_name="Test Dataset",
        source_id="seller-abc",
        source_url="https://example.invalid/test.csv",
        source_license="CC BY 4.0",
        retrieved_at=datetime(2026, 1, 1),
    )
    demo_seller = Seller(
        user_id=demo_user.id, business_name="Demo Shop (DEMO)", category="Test",
        source_type=SourceType.DEMO, is_demo=True,
    )
    db.add_all([seller, demo_seller])
    db.flush()
    db.add_all([
        TrustScore(seller_id=seller.id, score=50.0),
        TrustScore(seller_id=demo_seller.id, score=50.0),
    ])

    imported_product = Product(
        seller_id=seller.id, name="Imported item 1234", description="from a dataset",
        category="Imported", price=19.99, currency="BRL", stock=5,
        source_type=SourceType.PUBLIC_DATASET, source_name="Test Dataset",
        source_id="prod-1234", source_url="https://example.invalid/test.csv",
        source_license="CC BY 4.0", retrieved_at=datetime(2026, 1, 1),
    )
    demo_product = Product(
        seller_id=demo_seller.id, name="TEST LISTING - demo", description="demo",
        category="Test", price=100.0, stock=1,
        source_type=SourceType.DEMO, is_demo=True,
    )
    db.add_all([imported_product, demo_product])

    performance = SellerPerformance(
        seller_id=seller.id,
        delivered_orders=90, cancelled_orders=10, late_deliveries=7, total_orders=100,
        average_review_score=4.25, review_count=80, low_review_count=6,
        observation_start=datetime(2024, 1, 1), observation_end=datetime(2024, 12, 31),
        source_name="Test Dataset", source_url="https://example.invalid/test.csv",
        retrieved_at=datetime(2026, 1, 1),
    )
    db.add(performance)

    db.add(DataSource(
        name="Test Dataset", provider="Test Provider",
        source_type=SourceType.PUBLIC_DATASET,
        url="https://example.invalid/test.csv",
        license_name="CC BY 4.0", license_url="https://example.invalid/licence",
        citation="Test Provider (2026). Test Dataset.",
        retrieved_at=datetime(2026, 1, 1),
        file_sha256="0" * 64, file_bytes=1234,
        rows_in_source=1000, rows_ingested=100,
        component="Testing provenance",
        preprocessing="None; this row exists only for the test suite.",
        limitations="Not a real dataset.",
    ))
    db.commit()
    return {
        "seller_id": seller.id, "demo_seller_id": demo_seller.id,
        "product_id": imported_product.id, "demo_product_id": demo_product.id,
    }


# ------------------------------------------------------- record-level claims
def test_imported_product_declares_its_source(client, imported):
    body = client.get(f"/api/products/{imported['product_id']}").json()
    assert body["source_type"] == "PUBLIC_DATASET"
    assert body["is_demo"] is False
    assert body["source_name"] == "Test Dataset"
    assert body["source_id"] == "prod-1234"
    assert body["source_license"] == "CC BY 4.0"
    assert body["source_url"].startswith("https://")


def test_demo_product_is_labelled_demo(client, imported):
    body = client.get(f"/api/products/{imported['demo_product_id']}").json()
    assert body["source_type"] == "DEMO"
    assert body["is_demo"] is True


def test_imported_price_keeps_the_currency_it_was_recorded_in(client, imported):
    """A figure taken from a Brazilian dataset must not be served as rupees."""
    body = client.get(f"/api/products/{imported['product_id']}").json()
    assert body["currency"] == "BRL"
    assert body["price"] == 19.99


def test_seller_carries_provenance(client, imported):
    body = client.get(f"/api/sellers/{imported['seller_id']}").json()
    assert body["source_type"] == "PUBLIC_DATASET"
    assert body["source_name"] == "Test Dataset"


# ---------------------------------------------------------- trust reporting
def test_trust_reports_imported_behaviour_as_observed(client, imported):
    body = client.get(f"/api/trust/seller/{imported['seller_id']}").json()
    assert body["source_type"] == "PUBLIC_DATASET"

    performance = body["performance"]
    assert performance is not None, (
        "an imported seller's record must be published as observed behaviour, "
        "not presented as this marketplace's own orders"
    )
    assert performance["delivered_orders"] == 90
    assert performance["late_deliveries"] == 7
    assert performance["source_name"] == "Test Dataset"
    assert performance["observation_start"].startswith("2024-01-01")


def test_a_live_seller_has_no_imported_performance(client, seeded):
    body = client.get(f"/api/trust/seller/{seeded['seller_id']}").json()
    assert body["performance"] is None
    assert body["source_type"] == "DEMO"


def test_trust_counters_include_observed_performance(db, imported):
    """The trust score of an imported participant is computed from that
    participant's real delivery record, not from an empty one."""
    recalculate_seller_trust(db, imported["seller_id"], push_onchain=False)
    row = db.query(TrustScore).filter(
        TrustScore.seller_id == imported["seller_id"]
    ).first()
    assert row.successful_transactions == 90
    assert row.cancelled_transactions == 10
    assert row.average_rating == pytest.approx(4.25)


def test_low_reviews_are_not_counted_as_disputes(db, imported):
    """The source dataset has no dispute field. Six one-star reviews must not
    become six disputes."""
    row = db.query(TrustScore).filter(
        TrustScore.seller_id == imported["seller_id"]
    ).first()
    assert row.disputes == 0
    assert row.disputes_lost == 0


# ------------------------------------------------------- the public record
def test_data_sources_endpoint_is_public_and_complete(client, imported):
    response = client.get("/api/data-sources")
    assert response.status_code == 200
    rows = {r["name"]: r for r in response.json()}
    assert "Test Dataset" in rows

    row = rows["Test Dataset"]
    for field in ("provider", "url", "license_name", "citation", "component",
                  "preprocessing", "limitations", "file_sha256"):
        assert row[field], f"{field} must be published, so the claim can be checked"
    assert row["rows_in_source"] == 1000
    assert row["rows_ingested"] == 100
    assert len(row["file_sha256"]) == 64


def test_summary_separates_real_demo_and_live(client, imported):
    body = client.get("/api/data-sources/summary").json()
    products = body["records"]["products"]
    assert products["PUBLIC_DATASET"] >= 1
    assert products["DEMO"] >= 1
    assert products["total"] == sum(
        v for k, v in products.items() if k != "total"
    )
    assert set(body["live_activity"]) == {"orders", "disputes", "blockchain_transactions"}
    assert body["datasets"], "the summary must name the datasets it is summarising"


def test_unknown_data_source_is_404(client):
    assert client.get("/api/data-sources/999999").status_code == 404


# ------------------------------------------------------------- the seed rule
def test_seed_creates_no_orders_or_disputes():
    """Regression guard for the rule that replaced the old seed script: demo
    data is accounts and labelled listings only. Invented orders, invented
    disputes and invented recommendation impressions must not come back."""
    import inspect

    from scripts import seed

    source = inspect.getsource(seed)
    for banned in ("Order(", "Dispute(", "RecommendationEvent(", "random.choice"):
        assert banned not in source, (
            f"seed.py must not create {banned!r}: activity is produced by using "
            "the application, never generated"
        )


def test_ingestion_never_substitutes_generated_data():
    """A pipeline that cannot reach its source must fail, not invent rows."""
    import inspect

    from data_ingestion import common

    download = inspect.getsource(common.download)
    assert "raise RuntimeError" in download
    assert "No data is generated" in download


# --------------------------------------------------------------------------
# Settlement for sellers who have no wallet of their own.
#
# Most sellers in this catalogue are imported dataset participants. They have
# no Ethereum address, and none is ever invented for them. Escrow for their
# listings settles to a platform account instead - and these tests pin down
# that the distinction stays visible and the verification stays strict.
# --------------------------------------------------------------------------

def test_an_imported_seller_is_never_given_a_wallet_address(db, imported):
    """No real dataset participant may be handed an invented wallet."""
    rows = (
        db.query(Seller, User)
        .join(User, User.id == Seller.user_id)
        .filter(Seller.source_type == SourceType.PUBLIC_DATASET)
        .all()
    )
    assert rows, "expected at least one imported seller in the fixture"
    with_wallets = [s.business_name for s, u in rows if u.wallet_address]
    assert not with_wallets, (
        "Imported dataset sellers must not carry wallet addresses - escrow for "
        f"their listings settles to the platform account instead. Found: {with_wallets[:5]}"
    )


def test_settlement_mode_says_which_account_will_be_paid():
    """The payment hand-off must declare seller-settled vs platform-settled."""
    import inspect
    from app.routes import orders

    source = inspect.getsource(orders.build_escrow_intent)
    assert '"settlement_mode"' in source
    assert '"settlement_wallet"' in source
    assert '"settlement_note"' in source, (
        "A platform-settled payment must carry a note explaining it, so the "
        "interface can never imply the address belongs to the seller."
    )


def test_platform_settlement_is_not_the_oracle_account():
    """Settlement must be separable from platform authority.

    accounts[0] is the deployer, the trust oracle and the dispute arbiter.
    Paying escrow there would merge settlement with the keys that decide
    disputes, which is exactly the conflation this project argues against.
    """
    import ast
    import inspect
    import textwrap

    from app.blockchain import client as chain_client

    # Read the CODE, not the prose. The docstring names accounts[0] precisely
    # to explain why it is avoided, and an earlier version of this test failed
    # on its own explanation.
    source = inspect.getsource(chain_client.ChainClient.platform_settlement_address.fget)
    tree = ast.parse(textwrap.dedent(source))
    for node in ast.walk(tree):
        if isinstance(node, ast.Expr) and isinstance(node.value, ast.Constant):
            node.value.value = ""  # blank every string literal, docstring included
    code = ast.unparse(tree)

    assert "accounts[-1]" in code, "settlement must fall back to the LAST unlocked account"
    assert "accounts[0]" not in code, (
        "accounts[0] is the deployer, trust oracle and dispute arbiter - paying "
        "escrow there would merge settlement with the keys that decide disputes"
    )


def test_a_mismatched_payee_is_still_refused():
    """The relaxation must not become a hole.

    A seller without a wallet may settle ONLY to the platform account; any
    other address is refused, exactly as a mismatched seller wallet is.
    """
    import inspect
    from app.routes import blockchain as chain_routes

    source = inspect.getsource(chain_routes._assert_escrow_matches_order)
    assert "platform_settlement_address" in source
    assert "must name the platform" in source


def test_identity_and_payee_are_different_concepts(db, imported):
    """Who a seller IS on chain is not where their money GOES.

    An imported seller is identified in the registry by a derived address so
    their trust history stays their own, while the money settles to the
    platform account. Collapsing the two would either merge every imported
    seller into one registry entry, or send funds to an address nobody holds
    a key for.
    """
    from app.blockchain.client import get_chain_client

    client = get_chain_client()
    sellers = (
        db.query(Seller)
        .filter(Seller.source_type == SourceType.PUBLIC_DATASET)
        .all()
    )
    assert sellers, "expected an imported seller in the fixture"

    identities = {s.id: client.seller_identity_address(s) for s in sellers}
    for seller_id, identity in identities.items():
        assert identity, f"seller {seller_id} has no on-chain identity"
        assert identity.startswith("0x") and len(identity) == 42

    # distinct per seller, so trust histories never merge
    assert len(set(identities.values())) == len(identities)

    # and stable across calls, so a seller keeps the same record
    assert identities == {s.id: client.seller_identity_address(s) for s in sellers}
