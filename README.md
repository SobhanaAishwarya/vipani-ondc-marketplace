# Blockchain-AI Enhanced ONDC Implementation

An ONDC-**inspired** decentralized digital commerce platform combining AI fraud detection, a
hybrid recommendation engine, blockchain-backed trust scoring and smart-contract dispute
resolution.

Final-year engineering project · Project 3

> **Scope statement, up front.** This system is **not connected to the production ONDC
> network** and holds no network certification — it implements ONDC-inspired concepts, and
> the Beckn protocol layer itself is not built. It runs on a local Ethereum chain using
> ether with no monetary value for local development, and **is also deployed to the public
> Ethereum Sepolia testnet** ([TrustRegistry](https://sepolia.etherscan.io/address/0xeb3812Ea7679e238d61A25C6d4ed4aA74176dbc7),
> [MarketplaceEscrow](https://sepolia.etherscan.io/address/0xD62b93B5C0552dB5AFD00ED9dd280BC82804e052)), where the ether is
> likewise valueless. Its automated dispute resolution is a working mechanism, not legally
> binding arbitration.
>
> **On data:** the catalogue, the sellers, their delivery records and every model are built
> on real, licensed public datasets, and each record carries its source and the checksum of
> the file it came from — published at `/api/data-sources`. The only exceptions are a
> handful of clearly badged demo accounts and two `TEST LISTING` products. Orders, disputes
> and blockchain records are never pre-populated; they exist only when somebody uses the
> application. Two components that previously ran on generated data — a marketplace fraud
> model and a simulated click-through-rate study — have been **deleted**, not relabelled.

---

## Contents

1. [Problem statement](#1-problem-statement) · 2. [Objectives](#2-objectives) ·
3. [Assignment requirements](#3-assignment-requirements) ·
4. [System architecture](#4-system-architecture) · 5. [Technologies](#5-technologies) ·
6. [Quick start](#6-quick-start) · 7. [Installation](#7-installation) ·
8. [Environment setup](#8-environment-setup) · 9. [Database setup](#9-database-setup) ·
10. [ML setup](#10-ml-setup) · 11. [Truffle setup](#11-truffle-setup) ·
12. [Smart contract deployment](#12-smart-contract-deployment) ·
13. [MetaMask setup](#13-metamask-setup) · 14. [Ethereum testnet](#14-ethereum-testnet-sepolia) ·
15. [Backend](#15-backend) · 16. [Frontend](#16-frontend) · 17. [Running](#17-running-the-project) ·
18. [Testing](#18-testing) · 19. [Demo workflow](#19-demo-workflow) ·
20. [KPI results](#20-kpi-results) · 21. [Limitations](#21-limitations) ·
22. [Future work](#22-future-work)

---

## 1. Problem statement

The Open Network for Digital Commerce needs enhanced trust mechanisms and intelligent
matching between buyers and sellers. Current implementations lack sophisticated fraud
detection and personalized discovery features.

In an **open** network the problem is sharper than on a closed platform. A buyer app and a
seller app may have no relationship at all, so: whose reputation data do you trust, who
screens for fraud, and who adjudicates a dispute between parties on two different apps?

## 2. Objectives

1. Build a decentralized trust scoring system using blockchain.
2. Use blockchain for transaction verification.
3. Use AI for fraud detection.
4. Develop intelligent product/service matching algorithms.
5. Implement smart contracts for automated dispute resolution.
6. Demonstrate improved buyer–seller matching and reduced transaction disputes.

## 3. Assignment requirements

A full traceability matrix — every requirement mapped to its implementation, file and
demonstration — is in **[`docs/requirements-checklist.md`](docs/requirements-checklist.md)**.

## 4. System architecture

```
      FRONTEND (HTML/CSS/JS)  ───────────────────────►  MetaMask
        │                                                  │
        │ fetch + JWT                                      │ user signs
        ▼                                                  │
   FastAPI BACKEND ──► DATABASE (SQLite/Postgres/MySQL)     │
        │       └────► ML  (fraud model · recommender)      │
        │                                                  │
        │ web3.py (oracle writes)                           │ signed tx
        ▼                                                  ▼
            ETHEREUM  —  TrustRegistry.sol · MarketplaceEscrow.sol
```

Two distinct paths reach the chain: the **buyer** signs payments in MetaMask (the server
never sees that key), and the **marketplace** signs administrative writes with its own
oracle key. Details in [`docs/architecture-diagrams.md`](docs/architecture-diagrams.md).

### The order flow

```
browse → recommendations → trust score shown → place order
   → AI fraud model scores it
        ├─ HIGH risk → BLOCKED, admin alerted, fraud event on chain, no payment taken
        └─ acceptable → MetaMask → escrow contract → backend verifies the real receipt
              → CONFIRMED (hash, block, contract shown) → seller ships → buyer confirms
              → trust score recomputed and re-published on chain
              → dispute? → funds lock → decision engine → contract executes the outcome
```

## 5. Technologies

| Layer | Technology |
|---|---|
| Frontend | HTML5, CSS3, vanilla JavaScript (no build step) |
| Backend | Python 3.11, FastAPI, Pydantic v2, SQLAlchemy 2.0 |
| Database | SQLite (dev) · PostgreSQL / MySQL (production config supplied) |
| ML | scikit-learn, XGBoost, imbalanced-learn, pandas, NumPy, matplotlib, seaborn, joblib |
| Blockchain | Solidity 0.8.37 (pragma `^0.8.19`), **Truffle**, Ganache, **MetaMask**, Ethereum Sepolia |
| Web3 | web3.py (backend), `window.ethereum` (frontend) |
| Auth | JWT (HMAC-SHA256), bcrypt |
| Testing | pytest, Truffle/Mocha, Playwright |

## 6. Quick start

```bash
npm install && pip install -r requirements.txt
cp .env.example .env

npx ganache --chain.chainId 1337 --wallet.deterministic --server.port 8545   # terminal 1

cd blockchain && npx truffle migrate --network development --reset && cd ..  # terminal 2
python ml/fraud_detection/train_creditcard.py     # fraud model, real labelled data
python ml/fraud_detection/train_order_risk.py     # order-risk model, real order outcomes
python backend/scripts/seed.py --reset            # downloads + checksums the datasets
python backend/main.py
```

Open <http://localhost:8000>. Sign in with `buyer1@ondcdemo.in` / `Demo@1234`.

The seed step fetches two public datasets, verifies each file against its expected schema
and records its SHA-256. It takes a few minutes the first time and is cached afterwards.

## 7. Installation

```bash
python -m pip install -r requirements.txt
npm install
```

Full guide, including virtual environments: [`docs/setup.md`](docs/setup.md).

## 8. Environment setup

```bash
cp .env.example .env
```

Defaults work for local development unchanged. **No secret is ever hard-coded**; everything
sensitive is read from the environment, `.env` is gitignored, and `.env.example` contains
placeholders only.

## 9. Database setup

SQLite by default — nothing to install. For PostgreSQL or MySQL, set `DATABASE_URL`:

```env
DATABASE_URL=postgresql+psycopg2://ondc:ondc@localhost:5432/ondc
# DATABASE_URL=mysql+pymysql://ondc:ondc@localhost:3306/ondc
```

Then `python backend/scripts/seed.py --reset`. No code changes needed.

Twelve tables: `users`, `sellers`, `products`, `orders`, `transactions`, `trust_scores`,
`disputes`, `user_interactions`, `recommendation_events`, `fraud_predictions`, plus
`blockchain_records` and `fraud_alerts`.

## 10. ML setup

```bash
python ml/fraud_detection/download_dataset.py     # real ULB fraud dataset (~98 MB)
python ml/fraud_detection/train_creditcard.py     # fraud detection, KPI 2
python ml/fraud_detection/train_order_risk.py     # order risk — the model the app serves
python ml/recommendation/evaluate_ranking.py      # recommendation quality, KPI 3
```

Three learned components, each on its own real dataset. The order-risk model trains on
real Olist delivery outcomes and replaced a model that had been trained on 60,000
generated transactions. Methodology, protocols and every number:
**[`docs/ML.md`](docs/ML.md)** · [`docs/recommendation.md`](docs/recommendation.md).

## 11. Truffle setup

```bash
cd blockchain
npx truffle compile
npx truffle test --network development
```

If the machine cannot reach `binaries.soliditylang.org`, `solc@0.8.37` is installed from npm
and `truffle-config.js` picks it up automatically.

## 12. Smart contract deployment

```bash
cd blockchain
npx truffle migrate --network development --reset
```

Addresses land in `blockchain/build/contracts/*.json` and `build/deployment.json`. **The
backend and frontend read them from there — no address is hard-coded anywhere.**

## 13. MetaMask setup

1. Add a network: RPC `http://127.0.0.1:8545`, chain ID `1337`, symbol `ETH`.
2. Import a private key from the Ganache terminal output. Those keys are printed publicly
   and control only worthless local test ether. **Never import a real key.**
3. Sign in to the app and click **Connect MetaMask**.

Only your public address is stored. The application has no mechanism to request or read a
private key or seed phrase.

## 14. Ethereum testnet (Sepolia)

```
LOCAL IMPLEMENTATION : COMPLETE   (Ganache: 69 contract tests, 134 backend tests, 48/48 E2E)
SEPOLIA DEPLOYMENT   : COMPLETE   (5 November 2026, chain id 11155111)
SEPOLIA TESTING      : COMPLETE   (8/8 smoke tests against the live contracts)
SEPOLIA KPI 4        : mean 10.48 s, max 14.41 s over 8 writes - under 30 s
```

**Deployed contracts on Sepolia**

| Contract | Address | Gas used |
|---|---|---|
| `TrustRegistry` | [`0xeb3812Ea7679e238d61A25C6d4ed4aA74176dbc7`](https://sepolia.etherscan.io/address/0xeb3812Ea7679e238d61A25C6d4ed4aA74176dbc7) | 9,474,198 |
| `MarketplaceEscrow` | [`0xD62b93B5C0552dB5AFD00ED9dd280BC82804e052`](https://sepolia.etherscan.io/address/0xD62b93B5C0552dB5AFD00ED9dd280BC82804e052) | 12,066,961 |

Deployed from `0xcCCAbc56e18E2fe880fd49fcc78C0AE6F5e2bA07`, which is also the
trust oracle, the dispute arbiter and the platform settlement account. Splitting
those roles is a production concern, not an academic one, and the contracts
already support it through `BACKEND_SIGNER_ADDRESS`.

Total cost **0.00215 ETH** at a gas price of 0.1 gwei. Two deployment lessons
are recorded in [`docs/test-results.md`](docs/test-results.md): a hard-coded
5.5M gas ceiling in `truffle-config.js` was below the 9.5M these contracts
actually need, and an out-of-gas transaction burns the entire ceiling before it
fails; and the wallet provider defaults to a 2.5 gwei priority fee against a
Sepolia base fee of ~18 **wei**, which would have made the deployment cost
0.054 ETH instead of 0.00215.

**Windows, step by step:** [`docs/SEPOLIA-DEPLOYMENT-WINDOWS.md`](docs/SEPOLIA-DEPLOYMENT-WINDOWS.md)
— 18 steps from a fresh MetaMask wallet to recorded results, with a
troubleshooting section for the twelve failures that actually happen.

```env
BLOCKCHAIN_NETWORK=sepolia
SEPOLIA_RPC_URL=https://sepolia.infura.io/v3/YOUR_PROJECT_ID
DEPLOYER_PRIVATE_KEY=            # a FRESH test account, never one holding real funds
BACKEND_SIGNER_PRIVATE_KEY=      # simplest: the same key again
```

```powershell
# Windows, from the project root - preflight, compile, deploy, smoke test:
.\deploy-sepolia.ps1
```

```bash
# or, step by step on any platform:
python backend/scripts/preflight_sepolia.py          # validates .env, spends no gas
cd blockchain && npx truffle migrate --network sepolia
npx truffle test test/sepolia_smoke.test.js --network sepolia
```

`preflight_sepolia.py` checks key shapes, the RPC endpoint's chain id and your
account balance **without ever printing a private key**. The 8-transaction smoke
suite is used on Sepolia in place of the 51 local tests, which redeploy the
contracts in `beforeEach` and would cost hours and a great deal of faucet ether.

After migration the backend discovers the new addresses automatically from the
Truffle artifacts — nothing is copied by hand — and Etherscan links then appear
throughout the UI.

## 15. Backend

```bash
python backend/main.py
```

<http://localhost:8000> · API docs at <http://localhost:8000/docs>.

All 24 endpoints from the assignment's Section 21 are implemented, plus supporting routes
for sellers, admin, interactions and blockchain records.

## 16. Frontend

Served by the backend at the same origin — no separate process, no build step. The product
is called **Vipani**. 21 pages: landing, explore, categories, product detail, cart and
checkout, orders and order receipt, help & issues, sign-in, registration, about, data
sources, buyer account, seller dashboard/listings/orders, and the admin set — overview,
sellers & listings, order risk, ledger, issues, insights and a risk sandbox.

The interface follows one rule: **technical information appears where somebody is asking
for it, and nowhere else.** A product card carries a name, a price, a seller and a picture;
trust scores live on the seller panel, risk lives in the admin dashboard, transaction
hashes live on the receipt. Verified in a browser at 390 px, 768 px and 1380 px with no
console errors and no horizontal overflow.

## 17. Running the project

| Terminal | Command |
|---|---|
| 1 | `npx ganache --chain.chainId 1337 --wallet.deterministic --server.port 8545` |
| 2 | `python backend/main.py` |

## 18. Testing

```bash
cd backend && python -m pytest tests -q           # 125 backend + ML tests
cd blockchain && npx truffle test && cd ..        # 69 smart contract tests
python backend/scripts/e2e_demo.py                # end-to-end checks
```

**194 automated tests, all passing**, plus a browser sweep of every page at three widths.
Some of them exist to guard honesty rather than correctness — one fails if the seed script
ever invents an order again, another if the order-risk model's output is described as a
fraud probability. Details: **[`docs/TESTING.md`](docs/TESTING.md)**.

## 19. Demo workflow

1. **Browse as a visitor.** The landing page, explore, a category, a product. Nothing
   technical is on screen — this is the shopping experience a real buyer would meet.
2. **Open a seller's record** from a product page. A word and a badge on the page; the
   score, its five components, the imported delivery history and the on-chain publication
   one click behind it.
3. **Where the data comes from** (`/data-sources.html`) — every dataset with its licence,
   its SHA-256 and how many of its rows were loaded, read back from the ingestion record.
4. **Sign in as `buyer1@ondcdemo.in`** and buy something. Add to cart, checkout in three
   steps, connect the wallet at the point where it means something, sign, and watch the
   confirmation come back with a real transaction hash and block number.
5. **Open the order.** A delivery timeline, and a payment receipt read back from the
   contract.
6. **Sign in as `seller1@ondcdemo.in`** — mark it shipped, and watch the record move.
7. **Back as the buyer** — confirm delivery, which releases the escrow, or report an issue
   and follow the case.
8. **Sign in as `admin@ondcdemo.in`** — order risk, the ledger with real gas and block
   numbers, issues, and the insights page with the full offline ranking evaluation.
9. **Try the risk sandbox** (`/risk-sandbox.html`) — score a hypothetical order against the
   live model and see what stood out about it.

Script and likely viva questions: [`docs/viva-notes.md`](docs/viva-notes.md).

## 20. KPI results

| KPI | Target | Measured | Met |
|---|---|---|---|
| Smart contract deployment for trust scoring | deployed | `TrustRegistry` + `MarketplaceEscrow`, 69 contract tests | **Yes**, on a local chain |
| AI fraud detection accuracy | ≥ 85% | **99.95%** accuracy, PR-AUC **0.8225** (XGBoost, real ULB dataset) | **Yes** |
| Recommendation CTR improvement | ≥ +20% | **Not measurable.** NDCG@10 **+69.0%** over the popularity baseline, on real purchase histories | **Replaced** |
| Blockchain processing time | < 30 s | **0.117 s** mean over real on-chain writes, local chain | **Yes on Ganache** |
| Comprehensive testing on Ethereum testnet | — | Both contracts deployed to Sepolia (chain id 11155111); 69 contract tests on a local EVM plus the live smoke suite | **Yes** |

**Read these with their caveats, which are the interesting part.**

The fraud dataset is 0.17% fraud, so predicting "legitimate" for everything already scores
99.83%. Meeting an accuracy target here means very little, which is why selection used
PR-AUC and why precision (0.936) and recall (0.768) are reported beside it.

**The CTR target cannot be honestly met and no figure is offered for it.** A click-through
rate describes what real people clicked; this deployment has no users and no click log. The
simulated study that previously reported an improvement has been deleted. What replaced it
is ranking quality measured on 392,102 real purchase interactions with a temporal hold-out
— a different claim, labelled as one.

The blockchain timing is from a chain that mines instantly. Sepolia will add roughly twelve
seconds of block time to every transaction, and that figure will replace this one.

Full workings, protocols and confusion matrices:
**[`docs/kpi-results.md`](docs/kpi-results.md)**.

## 21. Limitations

- **The Beckn protocol layer is out of scope.** No BAP, BPP, gateway, registry, request
  signing or IGM issue lifecycle. The buyer application talks directly to one backend. The
  brief asks for the research paper's core concepts and no KPI names the protocol layer, so
  this was scoped out deliberately rather than left undone.
- **Not connected to ONDC** and holding no network certification.
- **Latency figures are from two different networks.** The sub-second write times come
  from Ganache, which mines instantly. The Sepolia measurements in
  `blockchain/build/sepolia-smoke-timings.json` are the ones that reflect a public
  network, and the two are never averaged together.
- **No CTR figure**, because there are no users to click. Ranking quality is measured
  instead and labelled as a different claim.
- **The order-risk model is modest.** ROC-AUC 0.63. Order failure is largely unpredictable
  from what is knowable at order time, and that is the finding rather than a hidden flaw.
  It is also trained on a Brazilian marketplace and transfers that population's patterns.
- **Dispute reduction is not measured.** Proving it would need a holdout group where held
  orders are deliberately allowed through.
- **Trust is computed off chain.** The chain proves what was published, not that the
  computation was right.
- **No product ratings and no product images** — neither dataset publishes them, so the
  interface shows their absence rather than inventing them.
- **No seller is verified.** Nothing in either dataset verifies a business identity, so
  every imported seller loses the 15-point verification component of their score.
- **A single arbiter key** settles escalated cases.
- **No device fingerprinting, IP reputation or graph features** in the risk model.
- **Testnet ether only.** No real settlement rail, and therefore none of the economic
  incentives that secure a real chain.

## 22. Future work

1. Multi-signature or DAO-based dispute arbitration instead of a single admin key.
2. Beckn protocol adapters and ONDC network registration.
3. Layer-2 deployment to make per-transaction on-chain writes economically sensible.
4. Online learning as confirmed fraud outcomes arrive.
5. Graph features to detect collusion rings.
6. A genuine holdout experiment to measure dispute reduction.
7. Zero-knowledge proofs so a seller can prove "trust score > 80" without revealing history.
8. Decentralized identity (DIDs and verifiable credentials) instead of bare addresses.

---

## Documentation

| Document | Contents |
|---|---|
| [`ARCHITECTURE.md`](docs/ARCHITECTURE.md) | **How the pieces connect, and why** |
| [`DATASETS.md`](docs/DATASETS.md) | **Every dataset: source, licence, what it feeds, what it cannot support** |
| [`ML.md`](docs/ML.md) | **All three models: protocols, results, limits** |
| [`SMART_CONTRACTS.md`](docs/SMART_CONTRACTS.md) | **The contract layer and its guards** |
| [`SECURITY.md`](docs/SECURITY.md) | **What is defended, and what is not** |
| [`TESTING.md`](docs/TESTING.md) | **What is tested and why those things** |
| [`DEPLOYMENT.md`](docs/DEPLOYMENT.md) | **Local, Sepolia, configuration, reproducing everything** |
| [`AUDIT_AND_PLAN.md`](docs/AUDIT_AND_PLAN.md) | Current state, remaining work, phase plan |
| [`requirements-checklist.md`](docs/requirements-checklist.md) | Assignment → implementation traceability matrix |
| [`architecture-diagrams.md`](docs/architecture-diagrams.md) | Component and sequence diagrams |
| [`cryptography.md`](docs/cryptography.md) | Hashing, signatures, keys, immutability |
| [`blockchain.md`](docs/blockchain.md) | Contracts, Truffle, MetaMask, networks |
| [`recommendation.md`](docs/recommendation.md) | Hybrid engine and matching score |
| [`trust-scoring.md`](docs/trust-scoring.md) | The exact trust formula |
| [`dispute-resolution.md`](docs/dispute-resolution.md) | The decision engine |
| [`ondc-context.md`](docs/ondc-context.md) | ONDC scope and limitations |
| [`research-mapping.md`](docs/research-mapping.md) | Paper concept → implementation → technology |
| [`kpi-results.md`](docs/kpi-results.md) | **All KPI numbers with workings** |
| [`test-results.md`](docs/test-results.md) | Test output and bugs found |
| [`RUN-THE-PROJECT.md`](docs/RUN-THE-PROJECT.md) | **Start here — run the whole project on Windows in 4 steps** |
| [`setup.md`](docs/setup.md) | Installation and troubleshooting |
| [`SEPOLIA-DEPLOYMENT-WINDOWS.md`](docs/SEPOLIA-DEPLOYMENT-WINDOWS.md) | **18-step Sepolia deployment from Windows, with troubleshooting** |
| [`viva-notes.md`](docs/viva-notes.md) | **Why each technology — plain language** |
| [`final-report.md`](docs/final-report.md) | 25-section academic report |

## Project structure

```
blockchain-ai-ondc/
├── backend/
│   ├── app/{routes,models,schemas,services,database,auth,blockchain}/
│   ├── data_ingestion/{common,product_ingestion,seller_performance_ingestion}.py
│   ├── scripts/{seed.py,e2e_demo.py,preflight_sepolia.py}
│   ├── tests/
│   └── main.py
├── ml/
│   ├── fraud_detection/{download_dataset,train_creditcard,train_order_risk,features}.py
│   ├── recommendation/{engine,evaluate_ranking}.py
│   └── {datasets,models,reports}/
├── blockchain/
│   ├── contracts/{TrustRegistry,MarketplaceEscrow}.sol
│   ├── migrations/ · test/ · scripts/
│   └── truffle-config.js
├── data/{raw,processed,metadata}/          # downloaded datasets + provenance manifests
├── frontend/{index.html,pages/,css/,js/}
├── docs/
├── .env.example · .gitignore · requirements.txt · package.json
```

## Honesty policy

No KPI, metric, test result, dataset row or transaction hash in this project is fabricated.

- Every KPI comes from a script in this repository that can be re-run, and every number in
  the documentation was produced by running it.
- **Nothing is generated to stand in for data that could not be obtained.** A pipeline that
  cannot reach its source fails loudly, and a test enforces that.
- **Two components that ran on generated data were deleted, not relabelled** — a fraud
  model trained on 60,000 invented transactions, and a simulated click-through-rate study.
  Their replacements train and evaluate on real public datasets.
- **There is no code path that generates a transaction hash.** Every hash came from a real
  receipt, which is why an unpaid order carries no hash at all rather than a convincing
  fake.
- **Every record says where it came from.** `source_type`, `source_name`, `source_id`,
  `source_url`, `source_license` and `retrieved_at` are on every row that represents the
  world, and the whole register — with file checksums and row counts — is public at
  `/api/data-sources`.
- Demo rows are flagged in the database and badged in the interface, so nobody has to
  guess which is which.
- Where a target could not be met honestly, that is stated instead of a number. Where one
  is met with a caveat, the caveat sits next to it.

## License

Academic project, provided as-is for educational purposes. The credit-card fraud dataset
belongs to the ULB Machine Learning Group and is subject to its own terms.

---

© 2026 Kantapalli Sobhana Aishwarya and the Vipani project team. All rights reserved. You're welcome to study this code and reuse small parts with credit; copying the whole project or submitting it as your own work is not permitted. See [LICENSE](LICENSE).
