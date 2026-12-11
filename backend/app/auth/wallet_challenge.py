"""Proof of wallet ownership by signature (EIP-191 `personal_sign`).

Why this exists: before this, linking a wallet was a bare claim. Any account
could assert any address, including a seller's, and the trust service publishes
scores keyed on that address - so a claimed address meant on-chain trust
updates could be attributed to someone else's record.

The flow:

  1. POST /api/auth/wallet/challenge  -> server returns a one-time message
     containing a random nonce, bound to the account id, with a timestamp.
  2. The browser asks MetaMask to sign that exact message. MetaMask signs it
     with the wallet's private key; the key never leaves the wallet.
  3. PUT /api/auth/wallet with the address and the signature. The server
     RECOVERS the signer's address from the signature and accepts the link only
     if the recovered address equals the claimed one.

The nonce is single-use and short-lived, so a signature captured elsewhere
cannot be replayed. Storage is in-process, which is adequate for this
single-process prototype and is recorded as a limitation.
"""
from __future__ import annotations

import secrets
import threading
import time

from eth_account import Account
from eth_account.messages import encode_defunct

from app.config import settings

_CHALLENGES: dict[int, tuple[str, float]] = {}
_LOCK = threading.Lock()


def _purge(now: float) -> None:
    stale = [uid for uid, (_, issued) in _CHALLENGES.items()
             if now - issued > settings.WALLET_CHALLENGE_TTL_SECONDS]
    for uid in stale:
        _CHALLENGES.pop(uid, None)


def issue_challenge(user_id: int) -> str:
    """Create (and store) a one-time message for this account to sign."""
    now = time.time()
    nonce = secrets.token_hex(16)
    message = (
        "Blockchain-AI Enhanced ONDC (academic project)\n"
        "Sign this message to link this wallet to your account.\n"
        "This is free and does not authorise any transaction.\n\n"
        f"Account: {user_id}\n"
        f"Nonce: {nonce}\n"
        f"Issued: {int(now)}"
    )
    with _LOCK:
        _purge(now)
        _CHALLENGES[user_id] = (message, now)
    return message


def verify_challenge(user_id: int, claimed_address: str, signature: str) -> bool:
    """Recover the signer and compare it with the claimed address.

    The challenge is consumed whether or not verification succeeds, so a failed
    attempt cannot be retried against the same nonce.
    """
    now = time.time()
    with _LOCK:
        _purge(now)
        entry = _CHALLENGES.pop(user_id, None)
    if entry is None:
        return False

    message, issued = entry
    if now - issued > settings.WALLET_CHALLENGE_TTL_SECONDS:
        return False

    try:
        recovered = Account.recover_message(encode_defunct(text=message), signature=signature)
    except Exception:  # noqa: BLE001 - any malformed signature is simply a failure
        return False

    return recovered.lower() == claimed_address.lower()


def _reset_for_tests() -> None:
    with _LOCK:
        _CHALLENGES.clear()
