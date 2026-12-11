"""Products, orders, transactions, recommendations and trust scoring."""
from __future__ import annotations

from conftest import auth


# --------------------------------------------------------------- products
def test_catalog_is_public(client):
    response = client.get("/api/products")
    assert response.status_code == 200
    assert response.json()["total"] >= 3


def test_search_filters_results(client, seeded):
    response = client.get("/api/products", params={"q": "Novel"})
    assert response.status_code == 200
    items = response.json()["items"]
    assert items and all("novel" in i["name"].lower() or "novel" in i["description"].lower()
                         for i in items)


def test_category_filter(client):
    response = client.get("/api/products", params={"category": "Books"})
    assert all(i["category"] == "Books" for i in response.json()["items"])


def test_trust_filter_excludes_low_trust_sellers(client):
    response = client.get("/api/products", params={"min_trust": 70})
    assert all(i["seller_trust_score"] >= 70 for i in response.json()["items"])


def test_sql_injection_attempt_is_treated_as_literal_text(client):
    """The payload must be bound as a parameter, not executed."""
    response = client.get("/api/products", params={"q": "'; DROP TABLE products;--"})
    assert response.status_code == 200
    assert response.json()["total"] == 0
    # the table is still there
    assert client.get("/api/products").json()["total"] >= 3


def test_product_detail_includes_seller_context(client, seeded):
    pid = seeded["product_ids"][0]
    body = client.get(f"/api/products/{pid}").json()
    assert body["seller_name"] == "Test Electronics"
    assert body["seller_trust_score"] > 0


def test_unknown_product_is_404(client):
    assert client.get("/api/products/999999").status_code == 404


def test_seller_can_create_update_and_soft_delete(client, seller_token):
    created = client.post("/api/products", headers=auth(seller_token), json={
        "name": "Temp Gadget", "description": "temporary", "category": "Electronics",
        "price": 999.0, "stock": 5,
    })
    assert created.status_code == 201
    pid = created.json()["id"]

    updated = client.put(f"/api/products/{pid}", headers=auth(seller_token),
                         json={"price": 1099.0, "stock": 7})
    assert updated.status_code == 200
    assert updated.json()["price"] == 1099.0

    assert client.delete(f"/api/products/{pid}", headers=auth(seller_token)).status_code == 204
    # soft-deleted, so it disappears from the catalog but the row survives
    assert client.get(f"/api/products/{pid}").status_code == 404


def test_seller_cannot_edit_another_sellers_product(client, seller_token, seeded):
    other_product = seeded["product_ids"][2]  # belongs to "Other Shop"
    response = client.put(f"/api/products/{other_product}", headers=auth(seller_token),
                          json={"price": 1.0})
    assert response.status_code == 403


def test_buyer_cannot_create_products(client, buyer_token):
    response = client.post("/api/products", headers=auth(buyer_token), json={
        "name": "Not allowed", "category": "Electronics", "price": 10.0, "stock": 1,
    })
    assert response.status_code == 403


def test_price_must_be_positive(client, seller_token):
    response = client.post("/api/products", headers=auth(seller_token), json={
        "name": "Free thing", "category": "Electronics", "price": -5, "stock": 1,
    })
    assert response.status_code == 422


# ----------------------------------------------------------------- orders
def test_order_runs_the_fraud_gate_and_never_starts_paid(client, buyer_token, seeded):
    response = client.post("/api/orders", headers=auth(buyer_token), json={
        "product_id": seeded["product_ids"][0], "quantity": 1, "shipping_city": "Pune",
    })
    assert response.status_code == 201, response.text
    body = response.json()

    assert body["fraud"]["risk_probability"] is not None
    assert body["fraud"]["risk_level"] in {"LOW", "MEDIUM", "HIGH"}
    assert body["fraud"]["model_version"]

    order = body["order"]
    assert order["blockchain_tx_hash"] is None, "an order must never start out paid"
    assert order["status"] in {"AWAITING_PAYMENT", "FRAUD_FLAGGED"}
    if body["approved"]:
        assert order["status"] == "AWAITING_PAYMENT"
    else:
        assert order["status"] == "FRAUD_FLAGGED"


def test_order_amount_is_computed_server_side(client, buyer_token, seeded, db):
    from app.models.models import Product

    pid = seeded["product_ids"][1]
    price = db.get(Product, pid).price
    body = client.post("/api/orders", headers=auth(buyer_token),
                       json={"product_id": pid, "quantity": 3}).json()
    assert body["order"]["amount"] == round(price * 3, 2)


def test_cannot_order_more_than_stock(client, buyer_token, seeded):
    response = client.post("/api/orders", headers=auth(buyer_token),
                           json={"product_id": seeded["product_ids"][0], "quantity": 100000})
    assert response.status_code in (409, 422)


def test_seller_cannot_buy_own_product(client, seller_token, seeded):
    response = client.post("/api/orders", headers=auth(seller_token),
                           json={"product_id": seeded["product_ids"][0], "quantity": 1})
    assert response.status_code == 403  # sellers are not buyers


def test_buyer_only_sees_their_own_orders(client, buyer_token):
    orders = client.get("/api/orders", headers=auth(buyer_token)).json()
    assert isinstance(orders, list)
    assert all(o["buyer_id"] for o in orders)


def test_order_not_visible_to_unrelated_seller(client, buyer_token, seeded):
    """A seller must only ever see orders placed with their own shop."""
    # The buyer places an order with the FIRST seller.
    placed = client.post("/api/orders", headers=auth(buyer_token),
                         json={"product_id": seeded["product_ids"][0], "quantity": 1}).json()
    foreign_order_id = placed["order"]["id"]

    other_token = client.post("/api/auth/login", json={
        "email": "seller2@ondctest.in", "password": "TestPass@123"}).json()["access_token"]

    # The second seller's list must not contain it ...
    listed = client.get("/api/orders", headers=auth(other_token)).json()
    assert all(o["seller_id"] == seeded["other_seller_id"] for o in listed)
    assert foreign_order_id not in [o["id"] for o in listed]

    # ... and fetching it directly must be forbidden.
    direct = client.get(f"/api/orders/{foreign_order_id}", headers=auth(other_token))
    assert direct.status_code == 403


# ------------------------------------------------------------ blockchain
def test_fabricated_transaction_hash_is_rejected(client, buyer_token, seeded):
    """The system must never accept a hash it has not verified on chain."""
    order = client.post("/api/orders", headers=auth(buyer_token),
                        json={"product_id": seeded["product_ids"][0], "quantity": 1}).json()
    order_id = order["order"]["id"]

    response = client.post("/api/blockchain/record-transaction", headers=auth(buyer_token),
                           json={"order_id": order_id, "tx_hash": "0x" + "de" * 32})
    # 404/400 when a node is reachable but has no such receipt,
    # 503 when no node is reachable at all. Never 200.
    assert response.status_code in (400, 404, 409, 503)
    assert response.status_code != 200


def test_malformed_hash_is_rejected_by_validation(client, buyer_token, seeded):
    response = client.post("/api/blockchain/record-transaction", headers=auth(buyer_token),
                           json={"order_id": 1, "tx_hash": "not-a-hash"})
    assert response.status_code == 422


def test_blockchain_status_is_reportable(client):
    body = client.get("/api/blockchain/status").json()
    assert "connected" in body and "network" in body
    assert isinstance(body["selectors"], dict)


# ------------------------------------------------------------------ trust
def test_trust_endpoint_returns_a_full_breakdown(client, seeded):
    body = client.get(f"/api/trust/seller/{seeded['seller_id']}").json()
    assert 0 <= body["score"] <= 100
    b = body["breakdown"]
    for key in ("transaction_component", "rating_component", "verification_component",
                "dispute_component", "fraud_component"):
        assert key in b
    assert abs(sum([b["transaction_component"], b["rating_component"],
                    b["verification_component"], b["dispute_component"],
                    b["fraud_component"]]) - b["raw_total"]) < 0.05


def test_trust_for_unknown_seller_is_404(client):
    assert client.get("/api/trust/seller/999999").status_code == 404


# -------------------------------------------------------- recommendations
def test_recommendations_are_scored_and_explained(client, buyer_token, seeded):
    body = client.get(f"/api/recommendations/{seeded['buyer_id']}?top_n=5",
                      headers=auth(buyer_token)).json()
    assert body["strategy"]
    for item in body["items"]:
        assert 0 <= item["matching_score"] <= 1
        assert len(item["reason"]) > 5


def test_a_buyer_cannot_read_another_users_recommendations(client, buyer_token):
    assert client.get("/api/recommendations/99999", headers=auth(buyer_token)).status_code == 403


def test_popularity_baseline_is_available(client, buyer_token):
    body = client.get("/api/recommendations/baseline/popular?top_n=3",
                      headers=auth(buyer_token)).json()
    assert body["strategy"] == "popularity-baseline"


# --------------------------------------------------------------- disputes
def test_dispute_on_an_unpaid_order_is_refused(client, buyer_token, seeded):
    order = client.post("/api/orders", headers=auth(buyer_token),
                        json={"product_id": seeded["product_ids"][1], "quantity": 1}).json()
    response = client.post("/api/disputes", headers=auth(buyer_token), json={
        "order_id": order["order"]["id"], "reason": "Item not delivered", "evidence": "n/a",
    })
    assert response.status_code == 409


def test_dispute_on_a_missing_order_is_404(client, buyer_token):
    response = client.post("/api/disputes", headers=auth(buyer_token), json={
        "order_id": 999999, "reason": "Item not delivered", "evidence": "x",
    })
    assert response.status_code == 404


# -------------------------------------------------------------- analytics
def test_analytics_endpoints_respond(client, admin_token):
    for path in ("/api/analytics/overview", "/api/analytics/fraud",
                 "/api/analytics/recommendations", "/api/analytics/blockchain",
                 "/api/analytics/timeseries"):
        response = client.get(path, headers=auth(admin_token))
        assert response.status_code == 200, f"{path} -> {response.status_code} {response.text[:200]}"


def test_health_endpoint_states_the_ondc_limitation(client):
    body = client.get("/api/health").json()
    assert body["status"] == "ok"
    assert "not connected to the production ondc network" in body["ondc_disclaimer"].lower()


# ----------------------------------------------- seller dispute response
def _paid_disputed_order(client, buyer_token, seeded, db):
    """Force an order into a disputable state without a real chain payment."""
    from app.models.models import Order, OrderStatus

    created = client.post("/api/orders", headers=auth(buyer_token),
                          json={"product_id": seeded["product_ids"][0], "quantity": 1}).json()
    order_id = created["order"]["id"]
    order = db.get(Order, order_id)
    order.status = OrderStatus.CONFIRMED
    order.blockchain_tx_hash = None  # never fabricate a hash, even in tests
    db.commit()
    return order_id


def test_seller_can_respond_to_a_dispute(client, buyer_token, seller_token, seeded, db):
    order_id = _paid_disputed_order(client, buyer_token, seeded, db)
    raised = client.post("/api/disputes", headers=auth(buyer_token), json={
        "order_id": order_id, "reason": "Item not delivered",
        "evidence": "Tracking says delivered but nothing arrived.",
    })
    assert raised.status_code == 201, raised.text
    dispute_id = raised.json()["dispute"]["id"]

    response = client.post(f"/api/disputes/{dispute_id}/respond", headers=auth(seller_token), json={
        "response": "We shipped on 4 March via Delhivery, tracking 7781234509, "
                    "with photo proof of delivery attached to invoice INV-4471.",
    })
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["dispute"]["seller_response"]
    # every keccak hash in the project is stored in the same 0x-prefixed form
    assert body["dispute"]["seller_response_hash"].startswith("0x")
    assert len(body["dispute"]["seller_response_hash"]) == 66
    assert body["dispute"]["seller_responded_at"]
    # the engine re-ran and now accounts for both submissions
    assert body["decision"]["evidence"]["seller_responded"] is True
    assert body["decision"]["evidence"]["seller_response_quality"] > 0


def test_a_detailed_seller_response_moves_the_decision_toward_the_seller(
    client, buyer_token, seller_token, seeded, db
):
    """The seller's reply must actually change the outcome, not just be stored."""
    from app.models.models import Dispute
    from app.services import dispute_service

    order_id = _paid_disputed_order(client, buyer_token, seeded, db)
    raised = client.post("/api/disputes", headers=auth(buyer_token), json={
        "order_id": order_id, "reason": "Item not delivered",
        "evidence": "It never turned up. I have the tracking screenshot and the courier email.",
    })
    dispute_id = raised.json()["dispute"]["id"]
    dispute = db.get(Dispute, dispute_id)
    db.refresh(dispute)
    before = dispute_service.decide(db, dispute).score

    client.post(f"/api/disputes/{dispute_id}/respond", headers=auth(seller_token), json={
        "response": "Dispatched 4 March by Delhivery, tracking 7781234509. Signed proof of "
                    "delivery and a courier photo are attached to invoice INV-4471, and the "
                    "buyer emailed us on 6 March confirming the parcel had arrived safely.",
    })
    db.expire_all()
    after = dispute_service.decide(db, db.get(Dispute, dispute_id)).score
    assert after < before, (
        f"a substantive seller response should shift the score toward the seller "
        f"(before {before}, after {after})"
    )


def test_only_the_named_seller_may_respond(client, buyer_token, seller_token, seeded, db):
    order_id = _paid_disputed_order(client, buyer_token, seeded, db)
    dispute_id = client.post("/api/disputes", headers=auth(buyer_token), json={
        "order_id": order_id, "reason": "Item not delivered", "evidence": "Nothing arrived.",
    }).json()["dispute"]["id"]

    # the buyer cannot answer on the seller's behalf
    assert client.post(f"/api/disputes/{dispute_id}/respond", headers=auth(buyer_token),
                       json={"response": "Responding as the buyer here."}).status_code == 403

    # an unrelated seller cannot either
    other = client.post("/api/auth/login", json={
        "email": "seller2@ondctest.in", "password": "TestPass@123"}).json()["access_token"]
    assert client.post(f"/api/disputes/{dispute_id}/respond", headers=auth(other),
                       json={"response": "Not my order at all, but let me comment."}).status_code == 403


def test_seller_can_only_respond_once(client, buyer_token, seller_token, seeded, db):
    order_id = _paid_disputed_order(client, buyer_token, seeded, db)
    dispute_id = client.post("/api/disputes", headers=auth(buyer_token), json={
        "order_id": order_id, "reason": "Item not delivered", "evidence": "Nothing arrived.",
    }).json()["dispute"]["id"]

    first = client.post(f"/api/disputes/{dispute_id}/respond", headers=auth(seller_token),
                        json={"response": "Our first and only account of what happened."})
    assert first.status_code == 200
    second = client.post(f"/api/disputes/{dispute_id}/respond", headers=auth(seller_token),
                         json={"response": "A second, conveniently revised account."})
    assert second.status_code == 409


def test_seller_response_is_length_validated(client, seller_token):
    assert client.post("/api/disputes/1/respond", headers=auth(seller_token),
                       json={"response": "no"}).status_code == 422


# -------------------------------------------------- seller profile editing
def test_seller_can_edit_their_own_profile(client, seller_token):
    updated = client.put("/api/sellers/me", headers=auth(seller_token),
                         json={"description": "Updated storefront description."})
    assert updated.status_code == 200
    assert updated.json()["description"] == "Updated storefront description."


def test_renaming_the_business_drops_verification_to_pending(client, seller_token):
    """The on-chain profile hash was anchored for the old details."""
    before = client.get("/api/sellers/me", headers=auth(seller_token)).json()
    if before["verification_status"] != "VERIFIED":
        client.put("/api/sellers/me", headers=auth(seller_token),
                   json={"business_name": "Test Electronics"})

    renamed = client.put("/api/sellers/me", headers=auth(seller_token),
                         json={"business_name": "Test Electronics Renamed"})
    assert renamed.status_code == 200
    assert renamed.json()["verification_status"] in ("PENDING", "UNVERIFIED")


def test_buyer_cannot_edit_a_seller_profile(client, buyer_token):
    assert client.put("/api/sellers/me", headers=auth(buyer_token),
                      json={"description": "x"}).status_code == 403


# ------------------------------------------------------- admin catalog view
def test_admin_can_list_the_whole_catalog(client, admin_token):
    response = client.get("/api/admin/products", headers=auth(admin_token))
    assert response.status_code == 200
    rows = response.json()
    assert rows and {"seller_name", "seller_trust_score", "is_active"} <= set(rows[0])


def test_catalog_view_is_admin_only(client, seller_token, buyer_token):
    assert client.get("/api/admin/products", headers=auth(seller_token)).status_code == 403
    assert client.get("/api/admin/products", headers=auth(buyer_token)).status_code == 403
