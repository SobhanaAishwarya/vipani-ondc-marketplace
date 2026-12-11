# System architecture

## Components

```
                        ┌─────────────────────────────┐
                        │   FRONTEND (HTML/CSS/JS)    │
                        │  buyer · seller · admin     │
                        └───────┬─────────────┬───────┘
                                │             │
                         fetch  │             │  window.ethereum
                        (JWT)   │             │
                                ▼             ▼
                ┌───────────────────────┐  ┌──────────────┐
                │   FastAPI BACKEND     │  │   MetaMask   │
                │  auth · products ·    │  │ (user signs) │
                │  orders · disputes ·  │  └──────┬───────┘
                │  trust · analytics    │         │
                └──┬─────────┬────────┬─┘         │
                   │         │        │           │
        ┌──────────▼──┐  ┌───▼─────┐  │           │
        │  DATABASE   │  │   ML    │  │           │
        │ SQLite /    │  │ fraud + │  │           │
        │ Postgres /  │  │ recsys  │  │           │
        │ MySQL       │  └─────────┘  │           │
        └─────────────┘               │           │
                                 web3 │           │ signed tx
                                      ▼           ▼
                        ┌─────────────────────────────┐
                        │      ETHEREUM NETWORK       │
                        │   Ganache  or  Sepolia      │
                        │  ┌───────────────────────┐  │
                        │  │  TrustRegistry.sol    │  │
                        │  │  MarketplaceEscrow.sol│  │
                        │  └───────────────────────┘  │
                        └─────────────────────────────┘
```

Two distinct paths reach the chain, and the distinction matters:

- **The buyer's path** — MetaMask signs the escrow payment with the buyer's key. The server
  never touches that key.
- **The marketplace's path** — the backend signs administrative writes (trust scores,
  dispute outcomes) with its own oracle key.

## Order sequence

```
Buyer            Frontend         Backend          ML          Chain
  │  place order    │                │              │            │
  ├────────────────►│  POST /orders  │              │            │
  │                 ├───────────────►│  features    │            │
  │                 │                ├─────────────►│            │
  │                 │                │◄─────────────┤ p(fraud)   │
  │                 │                │                           │
  │                 │      p ≥ 0.27  │──► FRAUD_FLAGGED, alert, recordFraudEvent ──►│
  │                 │                │                           │
  │                 │  escrow handoff│ (AWAITING_PAYMENT)        │
  │                 │◄───────────────┤                           │
  │  MetaMask popup │                │                           │
  │◄────────────────┤                │                           │
  │  approve        │                │                           │
  ├────────────────►│─────── signed createOrder{value} ─────────►│
  │                 │◄────── tx hash ───────────────────────────┤
  │                 │ POST record-tx │                           │
  │                 ├───────────────►│  getTransactionReceipt    │
  │                 │                ├──────────────────────────►│
  │                 │                │◄─── receipt (verified) ───┤
  │                 │◄───────────────┤  CONFIRMED                │
  │  hash + block   │                │                           │
  │◄────────────────┤                │──► recordTransaction, updateTrustScore ──►│
```

## Layers

| Layer | Technology | Responsibility |
|---|---|---|
| Presentation | HTML / CSS / vanilla JS | UI, MetaMask interaction |
| API | FastAPI + Pydantic | routing, validation, authorisation |
| Domain services | Python | trust, fraud, recommendations, disputes |
| ML | scikit-learn, XGBoost, imbalanced-learn | training and inference |
| Persistence | SQLAlchemy 2.0 | SQLite / PostgreSQL / MySQL |
| Chain bridge | web3.py | signing, sending, verifying |
| Contracts | Solidity 0.8.37 + Truffle | trust registry, escrow |

## Design decisions worth defending

**Why FastAPI?** Pydantic gives type-checked request validation for free, which together
with SQLAlchemy's parameter binding is the SQL-injection defence. The auto-generated
`/docs` page is also a genuinely useful demo asset.

**Why vanilla JavaScript, not React?** The whole project must run reliably in a viva with
two commands. No build step means no `node_modules` to install, no bundler to misconfigure
and nothing to break on a machine that is not the developer's. MetaMask integration needs no
framework.

**Why is the ML separate from the backend?** `ml/` has no database or FastAPI dependency, so
models can be trained, evaluated and unit-tested standalone. A single shared feature
contract (`ml/fraud_detection/features.py`) is imported by the generator, the trainer and
the serving code, which makes train/serve feature skew structurally impossible.

**Why compute trust off chain?** It needs ML output and rating data that do not belong on a
public ledger, and on-chain floating-point arithmetic is impractical. The chain stores the
*result* as an audit record. The trade-off is acknowledged in [`cryptography.md`](cryptography.md).

**Why fail soft on the blockchain?** An unreachable Ethereum node must not take the shop
offline. Every chain write is best-effort and every failure is visible in the UI rather than
silently swallowed — but a failed write is never reported as a success.

## Database schema

Ten mandated tables plus two additions (`blockchain_records` for the on-chain audit trail and
the timing KPI, `fraud_alerts` for the admin queue). Full listing in
[`requirements-checklist.md`](requirements-checklist.md).

Key relationships: `users 1–1 sellers`, `sellers 1–N products`, `orders N–1 buyer/seller/
product`, `orders 1–1 transactions`, `orders 1–1 disputes`, `sellers 1–1 trust_scores`.

## Security

| Concern | Mitigation |
|---|---|
| Password storage | bcrypt, cost 12, per-password salt |
| Session | HMAC-SHA256 JWT in `sessionStorage` (no cookie ⇒ no CSRF surface) |
| Authorisation | role dependencies on every protected route |
| SQL injection | SQLAlchemy parameter binding; no string-built SQL anywhere |
| XSS | every interpolated value passes through `esc()` before `innerHTML` |
| CORS | explicit origin allowlist, not `*` |
| Secrets | environment only; `.env` gitignored; `.env.example` has placeholders |
| Contract access | `onlyOwner` / `onlyOracle` / `onlyArbiter` |
| Reentrancy | mutex + checks-effects-interactions |
| Error leakage | a global handler returns a generic 500; stack traces stay in the log |
