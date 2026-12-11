# Phase 2 — Security hardening

**Completed 24 September 2026.** Scope: fix the genuine vulnerabilities found in
the Phase 1 audit before any ONDC network work is built on top of them. No
feature was removed and no unrelated behaviour was changed.

**Test results after this phase**

| Suite | Before | After |
|---|---|---|
| Backend + ML (`pytest`) | 94 passing | **111 passing** |
| Smart contracts (`truffle test`) | 59 passing | **69 passing** |
| End-to-end (`e2e_demo.py`) | 44/44 checks | **48/48 checks** |

All three were run on a fresh Ganache chain with freshly migrated contracts
after the final change.

---

## 1. The critical one: escrow payments were not bound to the order

**What was wrong.** `POST /api/blockchain/record-transaction` verified that a
transaction hash had a real, successful receipt whose `to` was the escrow
contract. That was the entire check. It never verified who funded the escrow,
how much, or which order it referenced.

The attack: place a ₹500,000 order, call `createOrder{value: 1 wei}` to an
unrelated address, then post that hash with the real order id. The receipt is
genuine and targets the escrow contract, so every check passed. The backend
marked the order CONFIRMED, decremented stock, and wrote a *successful
transaction* to the seller's on-chain trust record. Nothing bound a hash to one
order, so the same 1-wei hash could confirm unlimited orders.

**The fix** (`backend/app/routes/blockchain.py`, `_assert_escrow_matches_order`).
The escrow id now comes from the contract's own `OrderCreated` event, never from
the request body, and the escrow order is read back from the chain and checked
on five points:

1. `order_ref` equals `keccak256("ONDC-ORDER-{order.id}")` — the commitment the
   buyer's own calldata was built with.
2. The on-chain buyer is the wallet linked to the calling account.
3. The on-chain seller is this order's seller.
4. The escrowed amount covers the order value (overpayment allowed,
   underpayment rejected).
5. The escrow is still in the `Funded` state.

A hash already recorded against another order is rejected with 409.

`ChainClient.get_escrow_order()` — which returns exactly the fields needed and
**was already written but called from nowhere** — is now used, and was extended
to return `order_ref`.

**Escrow release had the same gap** (`orders.py`). Marking an order COMPLETED
with a transaction hash verified only that the hash was a successful escrow
transaction. A new `ChainClient.decode_escrow_call()` decodes the function
selector and order id from the calldata, and the route now requires the
transaction to be `confirmDelivery` **for this order's** escrow id.

**Proof:** `backend/tests/test_escrow_binding.py`, 8 tests, each driving the
route with a stub chain client — including `test_underpaid_escrow_is_rejected`,
which is the original attack, and `test_a_hash_cannot_confirm_two_orders`. The
rejection tests also assert that **nothing was written on chain** for a rejected
payment.

---

## 2. Wallet addresses could be claimed without proof

**What was wrong.** Linking a wallet was a bare assertion. `PUT /api/auth/wallet`
checked only that no other account held the address, and registration did not
even do that. `wallet_address` had no unique constraint, so the check was a race
with no database backstop. Since trust scores are published on chain keyed by
wallet address, an attacker could register with a seller's address and have that
seller's on-chain trust record attributed to their own business.

**The fix.** Ownership is now proved by signature (EIP-191 `personal_sign`):

- `POST /api/auth/wallet/challenge` issues a one-time message bound to the
  account, with a nonce and a 5-minute expiry
  (`backend/app/auth/wallet_challenge.py`).
- `PUT /api/auth/wallet` recovers the signer from the signature and accepts the
  link only if it matches the claimed address. The challenge is consumed on use,
  successful or not, so a signature cannot be replayed.
- Registration no longer accepts `wallet_address` at all (422 with an
  explanation) — ownership has not been proved at that point.
- `users.wallet_address` is now `unique=True, index=True`.
- The frontend requests the challenge and asks MetaMask to sign it
  (`frontend/js/wallet.js`). A declined signature is treated as a normal choice,
  not an error.

**Proof:** 5 tests in `test_auth.py` covering the happy path, a signature from a
different key, replay, claiming at registration, and the uniqueness clash. The
end-to-end script also asserts that a forged signature is rejected.

---

## 3. Authentication hardening

| Problem | Fix |
|---|---|
| `JWT_SECRET` fell back to a default published in this repository, so anyone could forge an admin token | `Settings.validate_for_runtime()` refuses to start when `APP_ENV` is not development and the secret is the default or shorter than 32 characters. Development stays permissive so the demo needs no setup |
| No rate limiting anywhere | `backend/app/auth/ratelimit.py` — fixed-window limiter on login and registration, counted per IP **and** per account; 10 attempts / 5 minutes by default; a successful login clears the counter |
| Password policy was length-only | Rejects a short denylist of the passwords that actually appear in guessing lists, requires two character classes, and blocks passwords containing the email local part |
| 12-hour tokens | Reduced to 8 hours. Full revocation would need server-side session state; recorded as a limitation rather than half-built |

The demo password `Demo@1234` still satisfies the policy, so the documentation,
seed data and video remain correct.

---

## 4. API surface

| Problem | Fix |
|---|---|
| `POST /api/fraud/predict` and `/api/fraud/model-info` were unauthenticated — an unlimited oracle for calibrating an evasion | Both now require a signed-in account; the feature list and decision thresholds are returned to admins only |
| `GET /api/blockchain/records?limit=-1` returned the whole table (`min()` clamped the top, not the bottom) | `Query(ge=1, le=500)` |
| `GET /api/admin/trust-scores` was unbounded | `limit` with an upper bound |
| The 503 body echoed `client.error`, which contains the RPC URL and therefore a hosted provider's API key | Generic message to the client; detail stays in the server log |
| Frontend page route used `str.startswith` for path containment | `Path.is_relative_to()` |
| One unescaped interpolation in the checkout pipeline (`s.sub`, fed from error messages) | Escaped |

---

## 5. Smart contracts

Three fixes, all covered by new tests (10 added, 69 total).

**Replay guards on `recordDispute` and `recordFraudEvent`** (`TrustRegistry.sol`).
`recordTransaction` already de-duplicated by order reference; these two did not,
so a faulty or compromised oracle could inflate a seller's dispute or fraud
counters without limit by resubmitting the same reference. Dispute records are
now keyed by `(orderRef, outcome)`, so the normal lifecycle (opened → resolved)
still records both stages while a replay of either is rejected.

**Gas stipend in `_pay`** (`MarketplaceEscrow.sol`). Forwarding all remaining gas
let a recipient contract burn it and revert the entire payout — including the
other party's leg of a split dispute resolution — instead of falling through to
the pull-over-push credit that exists for exactly this case. The call now carries
a 30,000 gas stipend. A new `GasBurner` test contract proves the payout now
succeeds and the funds are credited for withdrawal.

**Auto-release timeout** (`MarketplaceEscrow.sol`). A seller who shipped goods
had no path to payment if the buyer went silent: `confirmDelivery` is buyer-only
and `cancelOrder` refunds the buyer. `releaseAfterTimeout(orderId)` lets the
seller or an arbiter claim a still-`Funded` order after `autoReleaseDelay`
(default 14 days, bounded 1–90 days, owner-adjustable). A **disputed** order is
excluded, because its status is no longer `Funded` — the buyer's dispute window
is never shortened.

---

## 6. Dependencies

Upper bounds added for the three packages where a major version actually breaks
this code: `web3>=6.20,<8` (the client carries v6/v7 shims, not v8),
`scikit-learn>=1.4,<2` and `joblib>=1.4,<2` (the served model is a joblib
bundle). The rest are left as-is; full pinning is a reproducibility improvement
for later, not a security fix.

---

## Files changed

**Backend:** `app/config.py`, `app/main.py`, `app/auth/ratelimit.py` *(new)*,
`app/auth/wallet_challenge.py` *(new)*, `app/routes/auth.py`,
`app/routes/blockchain.py`, `app/routes/orders.py`, `app/routes/misc_routes.py`,
`app/blockchain/client.py`, `app/schemas/schemas.py`, `app/models/models.py`,
`scripts/e2e_demo.py`

**Contracts:** `contracts/TrustRegistry.sol`, `contracts/MarketplaceEscrow.sol`,
`contracts/test/GasBurner.sol` *(new)*

**Frontend:** `js/wallet.js`, `pages/product-detail.html`

**Tests:** `tests/test_escrow_binding.py` *(new, 8)*, `tests/test_auth.py`
*(+8)*, `tests/test_ml_and_logic.py` *(+2)*, `tests/conftest.py`,
`blockchain/test/trust_registry.test.js` *(+4)*,
`blockchain/test/marketplace_escrow.test.js` *(+6)*

**Config/docs:** `.env.example`, `requirements.txt`

---

## Known limitations, stated rather than hidden

1. **Rate limiting is in-process and in-memory.** It does not survive a restart
   and is not shared between workers. Correct for a single-process academic
   deployment; a multi-instance deployment would need Redis or an edge limit.
2. **Tokens cannot be revoked.** Logout is client-side. A stolen token is valid
   until it expires (now 8 hours). Proper revocation needs a `jti` denylist and
   server-side state.
3. **Wallet challenges are stored in process memory**, so a restart invalidates
   any challenge in flight. The user simply clicks Connect again.
4. **The default deployment still uses one key** as contract owner, oracle and
   arbiter. The code supports separating them via `BACKEND_SIGNER_ADDRESS`, and
   `.env.example` now explains the trade-off rather than silently recommending
   the single-key setup.
5. **A disputed order still depends on the arbiter.** Auto-release covers the
   silent-buyer case; if the arbiter key were lost, disputed funds would remain
   locked. A mutual-release or long-stop timeout for disputes was considered and
   left out deliberately — it changes dispute semantics, which belongs with the
   IGM work in the ONDC phase.
6. **No breached-password check.** A production system would query Have I Been
   Pwned's k-anonymity API; this project stays offline, so it uses a short
   denylist and character-class rules instead.

---

## What this does not change

The trust formula, dispute engine, recommendation engine, fraud model, ONDC
disclaimers, demo data and all existing UI flows are untouched. The only
behavioural changes a user sees are: MetaMask now asks for one signature when
connecting a wallet, and the fraud sandbox requires sign-in.
