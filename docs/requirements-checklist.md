# Requirements Checklist — Assignment Sheet → Implementation Mapping

> **Status: historical.** This is the original traceability plan; its `PLANNED` markers are
> the plan, not the current state. For what is built, measured and still outstanding see
> [`AUDIT_AND_PLAN.md`](AUDIT_AND_PLAN.md) and [`kpi-results.md`](kpi-results.md).
>
> Two rows below describe approaches that were deliberately abandoned. **A6** planned a CTR
> comparison over a *simulated interaction log*; that log was generated data, so it was removed
> and replaced with an offline ranking evaluation on real purchase histories, reported as a
> different claim. **A7** planned a dispute-rate comparison; no baseline exists to compare
> against, so it is reported as not measurable rather than estimated.


**Project 3: Blockchain-AI Enhanced ONDC Implementation**

This document is the authoritative traceability matrix. Every requirement from the
uploaded assignment sheet (and the expanded specification) is mapped to:

`Assignment Requirement → Implementation → File/Module → How It Will Be Demonstrated`

Status legend:
`PLANNED` · `BUILT` · `TESTED` · `MEASURED` (KPI with real numbers) · `SIMULATED` (clearly labelled)

> **This table is the pre-build mapping, written before implementation, and its
> `PLANNED` markers are preserved as a record of that plan.** For the current
> state of the project, read the status block immediately below and
> `docs/test-results.md`.

---

## CURRENT DEPLOYMENT STATUS

```
LOCAL IMPLEMENTATION : COMPLETE
SEPOLIA DEPLOYMENT   : COMPLETE (5 November 2026, chain id 11155111)
  TrustRegistry      : 0xeb3812Ea7679e238d61A25C6d4ed4aA74176dbc7
  MarketplaceEscrow  : 0xD62b93B5C0552dB5AFD00ED9dd280BC82804e052
SEPOLIA TESTING      : COMPLETE - 8/8 smoke tests, KPI 4 mean 10.48s / max 14.41s
```

**Verified locally, by test runs that were actually executed:**

| Suite | Result | Network |
|---|---|---|
| Solidity contract tests (`truffle test`) | 69 passing | Ganache, chain id 1337 |
| Backend + ML tests (`pytest`) | 111 passing | n/a |
| End-to-end demo (`e2e_demo.py`) | 48/48 checks passed | Ganache, chain id 1337 |

**Not yet verified, and not claimed:** anything requiring a public Ethereum
testnet. No contract of this project has been deployed to Sepolia, no Sepolia
transaction hash exists, and every timing figure in `docs/kpi-results.md`
labelled Ganache was measured on a local chain with instant mining. Those
figures are real measurements of a real EVM; they are not measurements of a
public network, and the documentation does not present them as such.

The Sepolia path has been inspected, corrected and validated as far as it can be
without network access: the Truffle configuration parses and resolves chain id
11155111, both contracts compile, the migration writes per-network deployment
records, the backend performs a strict chain-id-exact address lookup on Sepolia,
and `backend/scripts/preflight_sepolia.py` validates credentials offline. See
`docs/SEPOLIA-DEPLOYMENT-WINDOWS.md` for the 18-step procedure that would
complete it.

---

## A. Core requirements from the printed assignment sheet

| # | Assignment Requirement | Implementation | File / Module | How It Is Demonstrated | Status |
|---|---|---|---|---|---|
| A1 | Decentralized trust scoring system using blockchain | 0–100 transparent trust formula computed off-chain, mirrored on-chain so the record is tamper-evident | `backend/app/services/trust_service.py`, `blockchain/contracts/TrustRegistry.sol` | Seller Trust Score card in UI shows DB score **and** the on-chain score + tx hash | PLANNED |
| A2 | Blockchain for transaction verification | Every approved order is recorded on chain via `TrustRegistry.recordTransaction()`; hash stored in DB and shown in UI with explorer link | `blockchain/contracts/TrustRegistry.sol`, `backend/app/blockchain/client.py`, `backend/app/routes/blockchain.py` | Order confirmation page shows tx hash, block number, contract address, network, explorer link | PLANNED |
| A3 | AI for fraud detection | Supervised ML. Track A on the **real** ULB Credit Card Fraud dataset (benchmark/KPI evidence). Track B on ONDC-style order features (labelled SIMULATED generator) — this is the model served by the API | `ml/fraud_detection/`, `backend/app/services/fraud_service.py` | `POST /api/fraud/predict` returns probability + risk level; order flow blocks HIGH risk | PLANNED |
| A4 | Intelligent product/service matching algorithms | Hybrid recommender (content-based TF-IDF + item-item collaborative filtering + popularity fallback) then a buyer–seller matching re-rank using trust, rating, price, availability, fraud risk | `ml/recommendation/engine.py`, `backend/app/services/matching_service.py` | "Recommended for you" strip with score + human-readable reason per card | PLANNED |
| A5 | Smart contracts for automated dispute resolution | Escrow contract holds funds; decision engine produces REFUND_BUYER / RELEASE_SELLER / ESCALATE_ADMIN; outcome written on chain | `blockchain/contracts/MarketplaceEscrow.sol`, `backend/app/services/dispute_service.py` | Raise a dispute in buyer UI → automated decision → funds released/refunded on chain → visible in admin dispute dashboard | PLANNED |
| A6 | Demonstrate improved buyer-seller matching | Offline CTR evaluation: hybrid engine vs popularity baseline over simulated interaction log | `ml/recommendation/evaluate_ctr.py`, `ml/reports/ctr_evaluation.md` | Measured CTR improvement reported in `docs/kpi-results.md` and admin analytics | PLANNED |
| A7 | Demonstrate reduced transaction disputes | Dispute rate compared for orders passed by the fraud gate vs orders that would have been allowed without it | `ml/reports/`, `backend/app/services/analytics_service.py` | Admin analytics "Disputes over time" + dispute-rate comparison panel | PLANNED |

### KPIs from the sheet

| # | KPI (as printed) | Implementation | File / Module | Demonstrated by | Status |
|---|---|---|---|---|---|
| K1 | Smart contract deployment for trust scoring | `TrustRegistry.sol` deployed via Truffle migrations to Ganache (local) and Sepolia (testnet config supplied) | `blockchain/migrations/1_deploy_contracts.js`, `blockchain/truffle-config.js` | `truffle migrate` output + deployed address surfaced in `/api/blockchain/status` | PLANNED |
| K2 | AI model achieving 85%+ accuracy in fraud detection | Real training run; accuracy **and** precision/recall/F1/ROC-AUC reported. No fabrication — actual number printed whatever it is | `ml/fraud_detection/train_creditcard.py`, `ml/reports/fraud_model_report.md` | Reproducible training script + saved metrics JSON + confusion matrix PNG | PLANNED |
| K3 | Recommendation engine with improved CTR by 20% | Baseline CTR vs hybrid CTR measured offline on generated interaction data; improvement formula from the sheet | `ml/recommendation/evaluate_ctr.py` | `docs/kpi-results.md` with the real computed % and an explicit SIMULATED label | PLANNED |
| K4 | Blockchain transaction processing under 30 seconds | Wall-clock timing instrumented around submit → receipt for every on-chain write | `blockchain/scripts/measure_performance.js`, `backend/app/blockchain/client.py` | Timing table in `docs/kpi-results.md`, per-environment (Ganache vs Sepolia); live value shown on order confirmation | PLANNED |
| K5 | Comprehensive testing on Ethereum testnet | Truffle test suite runs against Ganache; identical suite runnable against Sepolia with `--network sepolia` | `blockchain/test/*.js` | `truffle test` output committed to `docs/test-results.md` | PLANNED |

### Prerequisites named in the sheet (must appear in the implementation)

| Technology (mandated) | Where it is used | Status |
|---|---|---|
| Solidity | `blockchain/contracts/TrustRegistry.sol`, `MarketplaceEscrow.sol` | PLANNED |
| Python | Backend (FastAPI), all ML | PLANNED |
| JavaScript | Frontend, Truffle migrations & tests | PLANNED |
| Machine learning fundamentals | Fraud detection + recommendation engine | PLANNED |
| **Truffle** | Compile / migrate / test — the only contract toolchain used | PLANNED |
| **MetaMask** | Browser wallet connect + transaction signing in the frontend | PLANNED |
| Ethereum testnet | Sepolia network config in `truffle-config.js` + `.env.example` | PLANNED |
| Cryptographic principles | `docs/cryptography.md` + keccak256 evidence hashing in the escrow contract | PLANNED |

---

## B. System flow (Section 1 of the specification)

| Step | Implementation | File / Module | Demonstrated by |
|---|---|---|---|
| Buyer registers / logs in | JWT auth, bcrypt hashing, role claims | `backend/app/routes/auth.py`, `backend/app/auth/security.py` | `register.html` / `login.html` |
| Buyer browses products | Paginated catalog + search + category filter | `backend/app/routes/products.py` | `pages/products.html` |
| Recommendation engine recommends | Hybrid engine, cached per user | `backend/app/services/recommendation_service.py` | Recommendation strip on buyer dashboard |
| Buyer selects product | Product detail + seller panel | `backend/app/routes/products.py` | `pages/product-detail.html` |
| System displays seller trust score | Trust card (DB + on-chain) | `backend/app/routes/trust.py` | TrustScoreCard component |
| Buyer places order | Order creation → fraud gate → escrow | `backend/app/routes/orders.py` | Checkout flow |
| Transaction sent to fraud detection | Feature extraction → model inference | `backend/app/services/fraud_service.py` | FraudRiskCard on checkout |
| Fraud probability computed | Saved to `fraud_predictions` | `backend/app/models/models.py` | Admin fraud dashboard |
| High risk → flagged, admin notified | Order status `FLAGGED`, alert row | `backend/app/routes/orders.py` | Admin fraud alerts table |
| Acceptable → proceeds | Order status `PENDING_PAYMENT` | same | Checkout continues |
| MetaMask wallet interaction | `eth_requestAccounts`, network check, `sendTransaction` | `frontend/js/wallet.js` | MetaMask popup during demo |
| Smart contract transaction | `MarketplaceEscrow.createOrder{value}` | `blockchain/contracts/MarketplaceEscrow.sol` | Contract call in MetaMask |
| Blockchain verification | Receipt polled, hash + block verified server-side | `backend/app/blockchain/client.py` | BlockchainTransaction component |
| Transaction hash generated | Stored on `orders.blockchain_tx_hash` | `backend/app/routes/blockchain.py` | Hash shown + explorer link |
| Order confirmed | Status `CONFIRMED` | `backend/app/routes/orders.py` | Order history |
| Seller receives order | Seller order queue | `backend/app/routes/orders.py` | Seller dashboard |
| Outcome updates trust score | Recompute + `updateTrustScore()` on chain | `backend/app/services/trust_service.py` | Trust score delta visible |
| Buyer raises dispute | Dispute creation with evidence hash | `backend/app/routes/disputes.py` | `pages/disputes.html` |
| Smart contract handles dispute | `raiseDispute()` → `resolveDispute()` | `MarketplaceEscrow.sol` | Funds move on chain |
| Resolution recorded | `disputes.resolution`, on-chain event | `backend/app/services/dispute_service.py` | DisputeCard |
| Trust score updated | Dispute penalty applied | `trust_service.py` | Score drop visible |
| Admin analytics dashboard | Aggregated metrics + charts | `backend/app/routes/analytics.py` | `pages/admin-analytics.html` |

---

## C. Database (Section 5)

All ten mandated tables plus supporting tables. SQLite for development, PostgreSQL/MySQL
configuration supplied via `DATABASE_URL`.

| Table | Model class | Notes |
|---|---|---|
| `users` | `User` | role enum BUYER/SELLER/ADMIN, `wallet_address` |
| `sellers` | `Seller` | `verification_status`, denormalised `trust_score` |
| `products` | `Product` | category, price, stock, rating, image_url |
| `orders` | `Order` | `fraud_score`, `blockchain_tx_hash`, status machine |
| `transactions` | `Transaction` | one per order, `blockchain_hash` |
| `trust_scores` | `TrustScore` | component counters + `updated_at` |
| `disputes` | `Dispute` | reason, evidence, status, resolution |
| `user_interactions` | `UserInteraction` | VIEW/CLICK/SEARCH/PURCHASE |
| `recommendation_events` | `RecommendationEvent` | shown / clicked / purchased → CTR |
| `fraud_predictions` | `FraudPrediction` | probability, prediction, `model_version` |
| `blockchain_records` | `BlockchainRecord` | *(addition)* every on-chain write + timing |
| `fraud_alerts` | `FraudAlert` | *(addition)* admin notification queue |

---

## D. API surface (Section 21) — all endpoints from the sheet

| Method | Path | Module |
|---|---|---|
| POST | `/api/auth/register` | `routes/auth.py` |
| POST | `/api/auth/login` | `routes/auth.py` |
| GET | `/api/auth/me` | `routes/auth.py` |
| GET | `/api/products` | `routes/products.py` |
| POST | `/api/products` | `routes/products.py` |
| GET | `/api/products/{id}` | `routes/products.py` |
| PUT | `/api/products/{id}` | `routes/products.py` |
| DELETE | `/api/products/{id}` | `routes/products.py` |
| POST | `/api/orders` | `routes/orders.py` |
| GET | `/api/orders` | `routes/orders.py` |
| GET | `/api/orders/{id}` | `routes/orders.py` |
| GET | `/api/recommendations/{user_id}` | `routes/recommendations.py` |
| POST | `/api/fraud/predict` | `routes/fraud.py` |
| GET | `/api/trust/seller/{seller_id}` | `routes/trust.py` |
| POST | `/api/blockchain/record-transaction` | `routes/blockchain.py` |
| GET | `/api/blockchain/transaction/{id}` | `routes/blockchain.py` |
| POST | `/api/disputes` | `routes/disputes.py` |
| GET | `/api/disputes` | `routes/disputes.py` |
| GET | `/api/disputes/{id}` | `routes/disputes.py` |
| POST | `/api/disputes/{id}/respond` | `routes/misc_routes.py` *(seller's right of reply)* |
| POST | `/api/disputes/{id}/resolve` | `routes/disputes.py` |
| GET | `/api/analytics/overview` | `routes/analytics.py` |
| GET | `/api/analytics/fraud` | `routes/analytics.py` |
| GET | `/api/analytics/recommendations` | `routes/analytics.py` |
| GET | `/api/analytics/blockchain` | `routes/analytics.py` |

---

## D2. Role capabilities (Section 4) — explicit coverage

| Role | Capability | Where |
|---|---|---|
| Buyer | register / login | `login.html`, `register.html` |
| Buyer | browse · search | `products.html` |
| Buyer | personalised recommendations | buyer dashboard + products page |
| Buyer | view seller trust score | `product-detail.html` TrustScoreCard |
| Buyer | purchase · connect MetaMask | checkout modal + `wallet.js` |
| Buyer | view blockchain transaction | BlockchainTransaction modal on `orders.html` |
| Buyer | order history · raise dispute · view status | `orders.html`, `disputes.html` |
| Seller | register / login · connect MetaMask | auth pages + seller dashboard |
| Seller | **create / edit seller profile** | `PUT /api/sellers/me`, seller dashboard profile card |
| Seller | add · edit · delete products | `seller-products.html` |
| Seller | view orders · transaction history | `seller-orders.html`, seller dashboard |
| Seller | view trust score | seller dashboard trust card |
| Seller | **respond to disputes** | `POST /api/disputes/{id}/respond`, `disputes.html` |
| Admin | view users | `admin-dashboard.html` |
| Admin | **view sellers · view products** | `admin-catalog.html` |
| Admin | view transactions · blockchain records | `admin-transactions.html` |
| Admin | view fraud alerts · fraud metrics | `admin-fraud.html` |
| Admin | view trust scores · verify sellers | `admin-catalog.html` |
| Admin | view disputes · resolve escalations | `admin-disputes.html` |
| Admin | recommendation analytics | `admin-analytics.html` |

## D3. UI components (Section 19)

| Component | Implementation |
|---|---|
| Navbar | `renderNavbar()` in `app.js` |
| **Sidebar** | `renderSidebar()` in `app.js`, on all 12 dashboard pages |
| ProductCard | `UI.productCard()` |
| RecommendationCard | `UI.productCard(item, { showReason: true })` |
| TrustScoreCard | trust panel on product detail + seller dashboard |
| FraudRiskCard | `UI.riskBadge()` + checkout assessment card |
| TransactionStatus | `UI.statusBadge()` |
| BlockchainTransaction | `UI.blockchainCard()` |
| OrderCard | `orderCard()` in `orders.html` |
| DisputeCard | `card()` in `disputes.html` / `admin-disputes.html` |
| AnalyticsChart | `barChart()` + `UI.meter()` |

## E. Honesty constraints (Sections 13, 15, 30, 31, 38)

| Constraint | How it is honoured |
|---|---|
| Do not fake 85% accuracy | Training script writes `ml/reports/fraud_metrics.json` from the actual run; docs quote that file |
| Do not fake 20% CTR | `evaluate_ctr.py` computes both CTRs and the improvement; output is whatever it is, tagged SIMULATED |
| Do not fake blockchain timing | Timings come from `time.perf_counter()` around submit→receipt, with environment recorded |
| Never generate fake tx hashes | Hashes only ever originate from a real `web3` receipt; there is no hash-synthesis code path |
| No production ONDC claim | `docs/ondc-context.md` states this is ONDC-*inspired*; no ONDC network calls exist |
| No secrets committed | `.env` gitignored, `.env.example` has placeholders only, no private key literal anywhere |
| Simulated data labelled | Generated datasets carry a `DEMO DATA` banner and `is_synthetic` flag |

---

## F. Deliverable documents

| Document | Purpose |
|---|---|
| `README.md` | 22-section complete guide per Section 33 |
| `docs/architecture-diagrams.md` | Component and data-flow architecture |
| `docs/cryptography.md` | Hashing, signatures, keys, immutability (Section 23) |
| `docs/blockchain.md` | Contracts, Truffle, MetaMask, testnet |
| `docs/ML.md` | Fraud pipeline, dataset choice justification |
| `docs/recommendation.md` | Engine design + CTR methodology |
| `docs/dispute-resolution.md` | Decision engine rules |
| `docs/trust-scoring.md` | The exact trust formula |
| `docs/research-mapping.md` | Paper concept → implementation → technology (Section 29) |
| `docs/ondc-context.md` | ONDC scope and limitations (Section 30) |
| `docs/setup.md` | Install and run |
| `docs/viva-notes.md` | Why each technology, in plain language (Section 34) |
| `docs/kpi-results.md` | All four measurable KPIs with real numbers |
| `docs/test-results.md` | Actual test output |
| `docs/final-report.md` | 25-section academic report (Section 40) |
