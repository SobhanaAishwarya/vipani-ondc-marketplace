# Security

What is defended, how, and — more importantly — what is not. This is a
prototype. It is written to be careful, not to be claimed as production secure.

`docs/PHASE2_SECURITY.md` is the record of the hardening pass and the
vulnerabilities it fixed; this document is the standing picture.

---

## 1. The one that mattered most: binding a payment to its order

A receipt that merely touched the escrow contract proves nothing. A buyer could
escrow one wei to an unrelated address and present that hash for a large order.

So `POST /api/blockchain/record-transaction` reads the escrow order back **from
the contract** and checks five things before it will confirm anything:

1. `order_ref` equals `keccak256("ONDC-ORDER-{order.id}")` — the commitment the
   buyer's own calldata was built with
2. the on-chain buyer is the wallet linked to the calling account
3. the on-chain seller is this order's seller
4. the escrowed amount covers the order value (overpayment allowed,
   underpayment rejected)
5. the escrow is still in the `Funded` state

The escrow id comes from the contract's own event, never from the request body,
which is attacker-controlled. A hash already recorded against another order is
refused. Releasing escrow is checked the same way: the calldata is decoded and
must be `confirmDelivery` for *this* order's escrow id.

Eight tests in `backend/tests/test_escrow_binding.py` drive each of these
failure paths.

---

## 2. Smart contracts

| Concern | How it is handled |
|---|---|
| Access control | `TrustRegistry` writes are oracle-only; escrow actions are restricted to the party entitled to them; ownership transfer is explicit |
| Reentrancy | checks-effects-interactions throughout, plus a mutex on the value-moving paths; proven with an attacker contract, not asserted |
| Gas griefing | a payee that burns all its gas cannot block a release — `_pay` forwards a 30,000 gas stipend and falls back to a pull-based withdrawal |
| Replay | an order reference can be recorded once; a dispute outcome once per dispute and outcome; a fraud event once per order |
| Arithmetic | Solidity 0.8.x (built with 0.8.37), so overflow reverts by default |
| Stuck funds | `releaseAfterTimeout()` after a 14-day delay, so a buyer who disappears cannot strand a seller's money forever |
| Input range | scores above 100 and probabilities above 10,000 bps revert |

Sensitive data never goes on chain. What is written is an order reference, a
hash of the evidence, a trust score, a dispute state, a timestamp and wallet
addresses. Catalogues, models, evidence text and personal data stay off chain.

---

## 3. Authentication and accounts

| Concern | How it is handled |
|---|---|
| Passwords | bcrypt, cost 12 |
| Tokens | JWT HS256, 8-hour expiry. The application refuses to start with the default secret outside development |
| Token storage | `sessionStorage`, not a cookie — so there is no CSRF surface on the API, and a closed tab ends the session |
| Brute force | per-address rate limiting on login and registration |
| Wallet ownership | a wallet cannot be claimed at signup. The server issues a one-time challenge, the wallet signs it, and the server recovers the signer — without this, any account could claim a seller's address and receive its on-chain trust updates |
| Replay of the challenge | single use, with a short TTL |
| Wallet uniqueness | one address per account, enforced at the database level |

---

## 4. API

| Concern | How it is handled |
|---|---|
| SQL injection | every filter binds parameters through SQLAlchemy; a payload like `'; DROP TABLE products;--` is searched for as literal text, and a test asserts the table survives |
| XSS | all user-supplied text passes through an escaping helper before it reaches `innerHTML` |
| Authorisation | an order, a dispute or a payment instruction can only be reached by its own party or an administrator; the checks are per-route, not per-page |
| The scoring endpoint as an oracle | `POST /api/fraud/predict` needs a token, and the thresholds are admin-only — otherwise an attacker could probe until they found a vector that scores under the block threshold, then shape real orders to match |
| Input validation | Pydantic models with explicit bounds on every numeric field |
| Error detail | the chain client's error text can contain an RPC URL carrying an API key, so it stays in the server log and never reaches a response body |
| Re-payment | a payment instruction is only issued for an order still awaiting payment |

---

## 5. Secrets

No key, password or RPC secret is in source. Configuration comes from
environment variables; `.env.example` documents them with placeholders and
`.env` is not committed. The deployment scripts read a mnemonic or private key
from the environment and never print it. No part of this system can request a
private key or a recovery phrase, and no interface asks for one.

---

## 6. What this is **not**

Stated plainly, because a prototype that claims production security is worse
than one that admits it is not:

- **The contracts have not been audited.** They are tested, including
  adversarially, by the same person who wrote them.
- **The decision engine is not arbitration.** It is a working mechanism with a
  documented formula. A real network would put a person and a legal framework
  behind that step.
- **There is no HTTPS, WAF, secret manager or key rotation** in this setup. The
  backend is meant to run behind something that provides them.
- **The arbiter is a single key.** In production that would be a multisig or a
  governance process, not one address.
- **Rate limiting is in-process.** It resets on restart and does not survive
  horizontal scaling.
- **The database is SQLite** by default, with no encryption at rest.
- **No formal verification, fuzzing campaign or third-party review** has been
  done on the contracts.
- **The chain is a test network.** The ether has no value, so the economic
  incentives that secure a real chain are absent.

---

## 7. Reporting

This is an academic project with no production deployment and no bug-bounty
process. If you find something wrong in it, the right response is to open an
issue against the repository.
