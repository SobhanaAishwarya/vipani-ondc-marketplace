"""Authentication, password hashing and role-based access control."""
from __future__ import annotations

from conftest import PASSWORD, auth

from app.auth.security import create_access_token, decode_access_token, hash_password, verify_password


# ------------------------------------------------------------------ hashing
def test_password_hash_is_salted_and_verifiable():
    a = hash_password("correct horse battery staple")
    b = hash_password("correct horse battery staple")
    assert a != b, "identical passwords must produce different hashes (random salt)"
    assert verify_password("correct horse battery staple", a)
    assert verify_password("correct horse battery staple", b)
    assert not verify_password("wrong password", a)


def test_plaintext_password_is_never_stored(db, seeded):
    from app.models.models import User

    user = db.get(User, seeded["buyer_id"])
    assert PASSWORD not in user.password
    assert user.password.startswith("$2")  # bcrypt prefix


def test_verify_password_rejects_malformed_hash():
    assert verify_password("anything", "not-a-bcrypt-hash") is False


# ---------------------------------------------------------------------- jwt
def test_token_roundtrip_carries_role():
    token = create_access_token(42, "ADMIN")
    claims = decode_access_token(token)
    assert claims["sub"] == "42"
    assert claims["role"] == "ADMIN"


def test_tampered_token_is_rejected():
    token = create_access_token(1, "BUYER")
    head, payload, signature = token.split(".")
    forged = f"{head}.{payload}.{'a' * len(signature)}"
    assert decode_access_token(forged) is None


# ------------------------------------------------------------- registration
def test_register_and_login(client):
    response = client.post("/api/auth/register", json={
        "name": "Fresh Buyer", "email": "fresh@ondctest.in",
        "password": "Another@Pass1", "role": "BUYER",
    })
    assert response.status_code == 201, response.text
    body = response.json()
    assert body["user"]["role"] == "BUYER"
    assert "access_token" in body

    login = client.post("/api/auth/login",
                        json={"email": "fresh@ondctest.in", "password": "Another@Pass1"})
    assert login.status_code == 200


def test_duplicate_email_is_rejected(client):
    payload = {"name": "Dup", "email": "dup@ondctest.in",
               "password": "Another@Pass1", "role": "BUYER"}
    assert client.post("/api/auth/register", json=payload).status_code == 201
    assert client.post("/api/auth/register", json=payload).status_code == 409


def test_admin_cannot_self_register(client):
    response = client.post("/api/auth/register", json={
        "name": "Sneaky", "email": "sneaky@ondctest.in",
        "password": "Another@Pass1", "role": "ADMIN",
    })
    assert response.status_code == 422


def test_seller_registration_requires_business_details(client):
    response = client.post("/api/auth/register", json={
        "name": "No Business", "email": "nobiz@ondctest.in",
        "password": "Another@Pass1", "role": "SELLER",
    })
    assert response.status_code == 422


def test_short_password_rejected(client):
    response = client.post("/api/auth/register", json={
        "name": "Short", "email": "short@ondctest.in",
        "password": "abc", "role": "BUYER",
    })
    assert response.status_code == 422


def test_login_failure_does_not_reveal_whether_the_email_exists(client, seeded):
    unknown = client.post("/api/auth/login",
                          json={"email": "nobody@ondctest.in", "password": "whatever1"})
    wrong = client.post("/api/auth/login",
                        json={"email": "buyer@ondctest.in", "password": "wrongpass1"})
    assert unknown.status_code == wrong.status_code == 401
    assert unknown.json()["detail"] == wrong.json()["detail"]


# ------------------------------------------------------------------- access
def test_me_requires_a_token(client):
    assert client.get("/api/auth/me").status_code == 401


def test_me_returns_the_caller(client, buyer_token):
    response = client.get("/api/auth/me", headers=auth(buyer_token))
    assert response.status_code == 200
    assert response.json()["email"] == "buyer@ondctest.in"


def test_buyer_cannot_reach_admin_endpoints(client, buyer_token):
    for path in ("/api/analytics/overview", "/api/admin/users", "/api/fraud/alerts"):
        assert client.get(path, headers=auth(buyer_token)).status_code == 403, path


def test_seller_cannot_reach_admin_endpoints(client, seller_token):
    assert client.get("/api/admin/users", headers=auth(seller_token)).status_code == 403


def test_admin_can_reach_admin_endpoints(client, admin_token):
    assert client.get("/api/analytics/overview", headers=auth(admin_token)).status_code == 200


def test_anonymous_is_rejected_from_protected_endpoints(client):
    assert client.get("/api/orders").status_code == 401
    assert client.get("/api/disputes").status_code == 401


# --------------------------------------------------------------- wallet linking
# Linking a wallet requires proof of control: the account asks for a challenge,
# signs it with the wallet's private key, and the server recovers the signer.
# Without this, any account could claim a seller's address and receive that
# seller's on-chain trust updates.

def _sign_challenge(client, token, account):
    from eth_account.messages import encode_defunct

    challenge = client.post("/api/auth/wallet/challenge", headers=auth(token))
    assert challenge.status_code == 200
    message = challenge.json()["message"]
    signature = account.sign_message(encode_defunct(text=message)).signature.hex()
    return signature if signature.startswith("0x") else "0x" + signature


def test_wallet_address_format_is_validated(client, buyer_token):
    from eth_account import Account

    account = Account.create()
    signature = _sign_challenge(client, buyer_token, account)

    bad = client.put(
        "/api/auth/wallet",
        json={"wallet_address": "not-an-address", "signature": signature},
        headers=auth(buyer_token),
    )
    assert bad.status_code == 422

    good = client.put(
        "/api/auth/wallet",
        json={"wallet_address": account.address, "signature": _sign_challenge(client, buyer_token, account)},
        headers=auth(buyer_token),
    )
    assert good.status_code == 200
    assert good.json()["wallet_address"].lower() == account.address.lower()


def test_wallet_link_requires_a_signature_from_that_wallet(client, buyer_token):
    """The core of the fix: a signature from a DIFFERENT key must not link."""
    from eth_account import Account

    claimed = Account.create()
    attacker = Account.create()

    forged = _sign_challenge(client, buyer_token, attacker)
    denied = client.put(
        "/api/auth/wallet",
        json={"wallet_address": claimed.address, "signature": forged},
        headers=auth(buyer_token),
    )
    assert denied.status_code == 401


def test_wallet_challenge_cannot_be_replayed(client, buyer_token):
    from eth_account import Account

    account = Account.create()
    signature = _sign_challenge(client, buyer_token, account)

    first = client.put(
        "/api/auth/wallet",
        json={"wallet_address": account.address, "signature": signature},
        headers=auth(buyer_token),
    )
    assert first.status_code == 200

    replay = client.put(
        "/api/auth/wallet",
        json={"wallet_address": account.address, "signature": signature},
        headers=auth(buyer_token),
    )
    assert replay.status_code == 401


def test_wallet_cannot_be_claimed_at_registration(client):
    """Registration accepts no wallet: ownership has not been proved yet."""
    response = client.post(
        "/api/auth/register",
        json={
            "name": "Wallet Claimer",
            "email": "claimer@ondctest.in",
            "password": "TestPass@123",
            "role": "BUYER",
            "wallet_address": "0x" + "ef" * 20,
        },
    )
    assert response.status_code == 422


def test_wallet_cannot_be_shared_between_accounts(client, buyer_token, seller_token):
    from eth_account import Account

    account = Account.create()
    assert client.put(
        "/api/auth/wallet",
        json={"wallet_address": account.address, "signature": _sign_challenge(client, buyer_token, account)},
        headers=auth(buyer_token),
    ).status_code == 200

    clash = client.put(
        "/api/auth/wallet",
        json={"wallet_address": account.address, "signature": _sign_challenge(client, seller_token, account)},
        headers=auth(seller_token),
    )
    assert clash.status_code == 409


# ------------------------------------------------------------------ throttling
def test_login_is_rate_limited(client):
    """bcrypt slows online guessing; it does not stop it. The limiter does."""
    from app.config import settings

    attempts = settings.AUTH_RATE_LIMIT_ATTEMPTS
    seen_429 = False
    for _ in range(attempts + 3):
        response = client.post(
            "/api/auth/login",
            json={"email": "buyer@ondctest.in", "password": "WrongPassword@1"},
        )
        if response.status_code == 429:
            seen_429 = True
            assert "Retry-After" in response.headers
            break
        assert response.status_code == 401
    assert seen_429, "guessing was never throttled"


def test_a_successful_login_clears_the_throttle(client):
    for _ in range(3):
        client.post("/api/auth/login",
                    json={"email": "buyer@ondctest.in", "password": "WrongPassword@1"})

    ok = client.post("/api/auth/login",
                     json={"email": "buyer@ondctest.in", "password": PASSWORD})
    assert ok.status_code == 200

    again = client.post("/api/auth/login",
                        json={"email": "buyer@ondctest.in", "password": PASSWORD})
    assert again.status_code == 200, "an honest user is not left throttled"


def test_weak_passwords_are_rejected_at_registration(client):
    for weak in ["password123", "alllowercase", "12345678"]:
        response = client.post("/api/auth/register", json={
            "name": "Weak Password", "email": f"weak.{weak}@ondctest.in",
            "password": weak, "role": "BUYER",
        })
        assert response.status_code == 422, weak


# -------------------------------------------------------- configuration guard
def test_production_refuses_the_published_default_secret():
    """The default JWT secret is in this repository, so anyone could forge an
    admin token. Startup must refuse it outside development."""
    from app.config import Settings

    settings = Settings()
    settings.ENV = "production"
    settings.DEBUG = False
    settings.JWT_SECRET = Settings.DEFAULT_JWT_SECRET
    problems = settings.validate_for_runtime()
    assert any("JWT_SECRET" in p for p in problems)

    settings.JWT_SECRET = "a" * 48
    assert settings.validate_for_runtime() == []
