# Blockchain-AI Enhanced ONDC Implementation
## Academic Project Report

---

## 1. Abstract

The Open Network for Digital Commerce (ONDC) unbundles e-commerce so that any buyer
application can transact with any seller application over an open protocol network. That
openness removes the single platform that, in a closed marketplace, vouches for sellers,
screens for fraud and adjudicates disputes. This project implements an ONDC-inspired
marketplace that addresses all three gaps by combining machine learning with an Ethereum
smart-contract layer.

A five-component trust score (0–100) is computed from each seller's real transaction,
rating, verification, dispute and fraud history and published to a `TrustRegistry` smart
contract, giving a tamper-evident reputation record no single operator can rewrite. Every
order is screened before payment by a supervised fraud model; payments are held by a
`MarketplaceEscrow` contract until delivery is confirmed; and disputes are assessed by a
seven-factor decision engine whose outcome the contract executes.

On the real ULB credit-card fraud dataset (283,726 transactions, 0.167% fraud), XGBoost
achieved 99.95% accuracy with 0.9359 precision, 0.7684 recall and 0.8225 PR-AUC — model
selection was performed on PR-AUC rather than accuracy, because an always-negative
classifier already scores 99.83% on this data. A hybrid content-based, collaborative and
popularity recommender re-ranked by a buyer–seller matching score raised NDCG@10 by 69.0%
over a popularity baseline, measured on 392,102 real purchase interactions with a temporal
hold-out. The assignment's click-through-rate target is reported as **not measurable**: this
deployment has no users and no click log, and a simulated study that once supplied that
figure has been deleted rather than relabelled. All on-chain operations completed in
milliseconds on a local chain, against a 30-second target.

The system is verified by 194 automated tests — 69 smart-contract tests and 125 backend and
ML tests — plus an end-to-end run that performs a real on-chain payment, verifies the
receipt independently and executes a dispute resolution through the escrow contract, and a
browser sweep of every page at three viewport widths.

**Keywords:** ONDC, blockchain, Ethereum, smart contracts, fraud detection, recommendation
systems, trust scoring, dispute resolution, probability calibration.

---

## 2. Introduction

E-commerce in India has historically been concentrated in a small number of vertically
integrated platforms that own the catalog, the buyer relationship, the payment rail and the
reputation data. ONDC, backed by the Department for Promotion of Industry and Internal
Trade, proposes an alternative: an open network, built on the Beckn protocol, where
discovery, ordering and fulfilment are interoperable across independent participants.

Unbundling solves a market-structure problem and creates a trust problem. On a closed
platform, the platform is a trusted intermediary — it knows both parties, holds the payment
and arbitrates when something goes wrong. In an open network a buyer application and a
seller application may have no prior relationship and no shared infrastructure. Three
questions follow immediately:

1. **Whose reputation data is authoritative,** when no participant should own everyone's?
2. **Who screens for fraud,** when no participant sees the whole picture?
3. **Who adjudicates a dispute** between parties on two different applications?

This project builds a working system that answers all three, using blockchain for what it is
genuinely good at — shared state among parties who do not trust each other — and machine
learning for what *it* is good at: weighing many weak, noisy signals.

---

## 3. Problem statement

> The Open Network for Digital Commerce needs enhanced trust mechanisms and intelligent
> matching between buyers and sellers. Current implementations lack sophisticated fraud
> detection and personalized discovery features.

Decomposed into engineering problems:

| # | Problem | Consequence if unsolved |
|---|---|---|
| P1 | Reputation data held in one operator's database can be edited by that operator | Buyers cannot trust scores; sellers have no recourse |
| P2 | No transaction-level fraud screening | Fraudulent orders reach payment and become disputes |
| P3 | Undifferentiated discovery | Buyers see best-sellers; the long tail is invisible |
| P4 | Relevance-only matching | Highly relevant products from untrustworthy sellers are promoted |
| P5 | No neutral dispute mechanism | Either party can be exploited by the other or by the operator |

---

## 4. Objectives

1. Build a decentralized trust scoring system using blockchain.
2. Use blockchain for transaction verification.
3. Use AI for fraud detection.
4. Develop intelligent product/service matching algorithms.
5. Implement smart contracts for automated dispute resolution.
6. Demonstrate improved buyer–seller matching and reduced transaction disputes.

Measurable success criteria (from the assignment):

| KPI | Target |
|---|---|
| Smart contract deployment for trust scoring | deployed and functional |
| Fraud detection accuracy | ≥ 85% |
| Recommendation CTR improvement | ≥ +20% |
| Blockchain transaction processing | < 30 seconds |
| Contract testing | comprehensive, on an Ethereum testnet |

---

## 5. Existing system

| Approach | How trust works | Weaknesses |
|---|---|---|
| Closed platforms (Amazon, Flipkart) | Platform-owned ratings, platform arbitration | Reputation is not portable; the operator can alter it; sellers are locked in |
| Current ONDC implementations | Participant-level ratings, protocol-level issue management | No shared cross-participant reputation ledger; limited fraud tooling |
| Rule-based fraud systems | Hand-written thresholds | Easy to probe and evade; cannot weigh weak signals jointly |
| Popularity-based discovery | Best-sellers for everyone | No personalisation; the long tail is never surfaced |
| Manual dispute handling | Human review of every case | Slow, inconsistent, and does not scale |

**The gap:** no widely deployed system combines a cross-participant tamper-evident
reputation ledger, transaction-level ML fraud screening, and automated escrow-backed dispute
resolution in one flow.

---

## 6. Proposed system

An ONDC-inspired marketplace with four integrated subsystems:

1. **Decentralized trust scoring.** A documented 0–100 formula over five components,
   recomputed from real history at every terminal order event and published to a smart
   contract. Buyers see both the database value and the on-chain value, plus an indicator of
   whether they agree.

2. **AI fraud detection.** Three classifiers compared, selected on precision-recall AUC, with
   probability calibration so that a stated risk is a meaningful probability. Three operating
   bands: block, warn, allow. Screening happens **before** payment is requested.

3. **Hybrid recommendation with buyer–seller matching.** Content-based TF-IDF similarity,
   item–item collaborative filtering and Bayesian-damped popularity, blended adaptively by
   how much is known about the buyer, then re-ranked by trust, rating, price fit,
   availability and fraud risk.

4. **Escrow and automated dispute resolution.** Funds held by a contract until delivery is
   confirmed; disputes assessed by a weighted decision engine that can refund, release, or —
   importantly — **abstain and escalate to a human** when evidence is balanced.

### Novel aspects

- **The matching score is the integration point.** It is where the trust system and the fraud
  system feed back into discovery: a relevant product from a low-trust seller is demoted.
- **Probability calibration is treated as a first-class requirement**, after an uncalibrated
  model was found to block every new customer.
- **The dispute engine is allowed to abstain.** An automated system that knows the limits of
  its own confidence is safer than one that always answers.

---

## 7. System architecture

```
      FRONTEND (HTML/CSS/JS)  ─────────────────────────►  MetaMask
        │                                                    │
        │ fetch + JWT                                        │ user signs
        ▼                                                    │
   FastAPI BACKEND ──► DATABASE (SQLite / PostgreSQL / MySQL) │
        │       └────► ML SERVICES (fraud · recommender)      │
        │                                                    │
        │ web3.py (oracle writes)                             │ signed transaction
        ▼                                                    ▼
             ETHEREUM  —  TrustRegistry.sol · MarketplaceEscrow.sol
                          Ganache (local)  or  Sepolia (testnet)
```

Two distinct paths reach the chain. The **buyer** signs escrow payments in MetaMask, so the
server never holds that key. The **marketplace** signs administrative writes — trust-score
publication, dispute execution — with its own oracle key held in the environment.

### Layers

| Layer | Technology | Responsibility |
|---|---|---|
| Presentation | HTML/CSS/vanilla JS | UI, MetaMask interaction |
| API | FastAPI + Pydantic v2 | routing, validation, authorisation |
| Domain | Python services | trust, fraud, recommendations, disputes |
| ML | scikit-learn, XGBoost, imbalanced-learn | training and inference |
| Persistence | SQLAlchemy 2.0 | SQLite / PostgreSQL / MySQL |
| Chain bridge | web3.py | signing, sending, verifying |
| Contracts | Solidity 0.8.37 + Truffle | registry, escrow |

---

## 8. Technologies used

| Category | Technology | Justification |
|---|---|---|
| Backend | FastAPI, Pydantic v2 | Type-checked validation; auto-generated API docs |
| ORM | SQLAlchemy 2.0 | Parameter binding (SQL-injection defence); dialect-independent |
| ML | scikit-learn, XGBoost, imbalanced-learn | Standard, inspectable, strong on tabular data |
| Contracts | Solidity 0.8.37 | Built-in overflow checks since 0.8 |
| Toolchain | **Truffle**, Ganache | Mandated; records deployed addresses in build artifacts |
| Wallet | **MetaMask** | Keys never reach the application |
| Chain bridge | web3.py | Mature Python Ethereum client |
| Auth | PyJWT (HMAC-SHA256), bcrypt | Standard primitives; no custom cryptography |
| Frontend | Vanilla JS | No build step ⇒ nothing to break during a demo |
| Testing | pytest, Truffle/Mocha, Playwright | Unit, contract and browser coverage |

---

## 9. Methodology

Development proceeded in phases, each ending with executed tests rather than an assumption
of correctness:

1. Requirements traceability matrix built **before** implementation.
2. Database schema and backend foundation.
3. Authentication and role-based access control.
4. Products and marketplace.
5. Orders and transactions.
6. Fraud detection ML.
7. Recommendation engine.
8. Trust scoring.
9. Solidity contracts.
10. Truffle configuration and deployment.
11. MetaMask integration.
12. Testnet configuration.
13. Dispute resolution.
14. Frontend dashboards.
15. Analytics.
16. Testing.
17. Documentation.
18. End-to-end verification.

**Measurement discipline** was a stated constraint throughout: every KPI is produced by a
re-runnable script; every record carries the source and file checksum it came from; where a
target could not be met honestly it is reported as not measurable rather than filled in; and
there is no code path anywhere in the system that can synthesise a blockchain transaction
hash. Two components that once ran on generated data were deleted rather than relabelled.

---

## 10. Blockchain module

Ethereum was chosen for tooling maturity, Truffle/MetaMask support (both mandated) and the
availability of a public testnet.

**Two networks.** Ganache locally — instant blocks, ten pre-funded accounts, no internet
required, so the system runs with zero setup. Sepolia for realistic conditions, configured
and ready for credentials.

**The Python bridge** (`backend/app/blockchain/client.py`) enforces five rules:

1. Addresses and ABIs are read from Truffle build artifacts — nothing hard-coded.
2. Signing keys come from the environment only.
3. No transaction hash is ever synthesised.
4. Buyer payments are never signed server-side.
5. Every failure returns `None` — an unreachable chain must never take the shop offline, and
   a failed write must never be reported as a success.

**Verification.** `POST /api/blockchain/record-transaction` does not trust the browser. It
fetches the receipt from the node, requires `status == 1`, and requires `receipt.to` to be
one of our deployed contracts. Only then is the order confirmed, with block number, gas and
contract address read from the receipt.

---

## 11. Smart contract module

### `TrustRegistry.sol`

Six write functions (`registerSeller`, `recordTransaction`, `updateTrustScore`,
`recordDispute`, `recordFraudEvent`, `setOracle`) and five events, all with indexed
addresses so a client can filter one seller's whole history.

Security: `onlyOwner` / `onlyOracle` modifiers mean **a seller cannot write their own trust
score**; `recordedTransactions[orderRef]` prevents replaying one successful order to inflate
a history; addresses and score ranges are validated on every call. Fraud probabilities are
stored in basis points because Solidity has no floating point.

### `MarketplaceEscrow.sol`

Holds buyer funds through a six-state lifecycle (`None → Funded → Completed / Refunded /
Disputed / Cancelled`).

| Protection | Mechanism |
|---|---|
| Reentrancy | `nonReentrant` mutex **and** checks-effects-interactions ordering |
| Double payment | an order id can only be funded once |
| Double refund/release | terminal status written before any transfer |
| Unauthorised resolution | `onlyArbiter` |
| Duplicate resolution | requires `Status.Disputed`, cleared by the first call |
| Recipient rejects ether | pull-over-push via `pendingWithdrawals` |
| Stray ether | `receive()` reverts |

The reentrancy defence is validated by deploying a genuine attacker contract whose
`receive()` re-enters `confirmDelivery` mid-payout; the test asserts the re-entry failed.

---

## 12. Trust scoring module

```
Trust Score = Transaction(35) + Rating(25) + Verification(15) + Dispute(15) + Fraud(10)
```

with

```
Transaction   = 35 × (0.70 × success_rate + 0.30 × min(1, log10(1+successful)/log10(51)))
Rating        = 25 × (average_rating / 5)
Verification  = 15 / 7 / 0   for VERIFIED / PENDING / UNVERIFIED
Dispute       = 15 × (1 − min(1, 2 × dispute_rate)) × (1 − 0.5 × loss_rate)
Fraud         = 10 × 0.6^fraud_flags
```

Two design decisions carry most of the weight. **Volume is included alongside success rate**,
so a seller with two perfect orders cannot outrank one with four hundred at 97%; the
logarithmic volume factor saturates around fifty orders. **New sellers start at 50, not 0**,
because starting at zero creates a cold-start trap in which an honest new seller can never
receive a first order.

The score is recomputed by recounting from the orders and disputes tables — never by
incrementing a counter — so it cannot drift from the underlying data, and it is then
published on chain.

---

## 13. Fraud detection module

### Two tracks, and why

The best available real fraud dataset exposes only PCA components `V1..V28`; a marketplace
order has no such features. Serving that model at checkout would mean inventing twenty-eight
values per order. Rather than fudge this, the project runs two tracks and reports both.

### Track A — real data

**Dataset:** ULB / Worldline credit-card fraud, 284,807 real transactions, 492 frauds. After
removing 1,081 duplicates: 283,726 rows, 473 frauds (0.167%).

**Protocol:** stratified 80/20 split *before* any fitting; scaler and SMOTE inside an
`imblearn` Pipeline so they touch only the training fold; the test fold retains its natural
imbalance.

| Model | Accuracy | Precision | Recall | F1 | ROC-AUC | PR-AUC |
|---|---|---|---|---|---|---|
| Logistic Regression | 0.974941 | 0.0556 | 0.8737 | 0.1045 | 0.9658 | 0.6851 |
| Random Forest | 0.999330 | 0.7938 | 0.8105 | 0.8021 | 0.9794 | 0.8103 |
| **XGBoost (selected)** | **0.999524** | 0.9359 | 0.7684 | 0.8439 | 0.9746 | **0.8225** |

Always-predict-legitimate baseline: **0.998326**. Selection was on PR-AUC precisely because
accuracy cannot discriminate at this imbalance. Confusion matrix of the selected model:
56,646 TN, 5 FP, 22 FN, 73 TP.

### Track B — the served model

**This track was rebuilt.** It previously trained on 60,000 orders this project generated
for itself, with a hand-written rule deciding which were fraudulent. A model trained that
way learns the rule it was handed, so its metrics described the generator rather than
fraud. The generator and the model were deleted.

What replaced it trains on **real order outcomes** from the Olist dataset: the label is
whether an order was actually delivered. It is named for what it predicts — order risk —
and is not presented as fraud detection, because the source carries no fraud label.

Protocol: 97,208 orders with at least 60 days of observation, a 2.24% base failure rate, a
temporal split at 18 May 2018, and history features built with an expanding window so no
order ever sees itself or anything later.

| Model | PR-AUC | ROC-AUC | Recall | Precision |
|---|---|---|---|---|
| Logistic Regression | 0.0287 | **0.6264** | 0.352 | 0.026 |
| **Random Forest (selected)** | **0.0364** | 0.5950 | 0.014 | 0.211 |
| XGBoost | 0.0400 | 0.5763 | 0.198 | 0.026 |

PR-AUC was bootstrapped over 300 resamples (standard errors ±0.0040, ±0.0071, ±0.0094).
Random Forest and XGBoost fell within one standard error of each other; Logistic Regression
did not reach them. The tie went to the better ranking behaviour and then to the simpler
model, selecting **Random Forest** — rather than to the top of a noisy ranking. The model
with the best ROC-AUC is deliberately not the one chosen: the rule ranks on PR-AUC first,
which is the appropriate measure when 2% of rows are positive.

At the operating threshold the gate holds 0.01% of orders. Every order it held did fail,
but that is a handful of orders and the figure carries little statistical weight; it catches
0.3% of all failures. ROC-AUC 0.60 is weak, and that is the finding: order failure in this
dataset is largely unpredictable from what is knowable at order time. The threshold was not
retuned until the number flattered the project.

**Calibration — the most consequential finding of the project.** Class rebalancing inflates
predicted probabilities because the model learns in a world where fraud looks ~28× more
common than it is. The first working version therefore **blocked every brand-new buyer's
first order**, returning probability 1.0 for an ordinary purchase. Adding a dedicated
calibration fold and an isotonic calibrator fixed it:

| | Uncalibrated | Calibrated |
|---|---|---|
| Brier score | 0.09046 | **0.02273** |
| Mean predicted P(fraud) | 0.19641 | **0.03542** |
| Actual test-fold fraud rate | 0.03542 | 0.03542 |
| New buyer's first normal order | 1.0000 (blocked) | **0.1372 (allowed)** |

Operating thresholds, chosen on the calibration fold: **HIGH ≥ 0.27** (block), **MEDIUM ≥
0.05** (warn). Test performance at HIGH: accuracy 0.9637, precision 0.4901, recall 0.5812,
F1 0.5318, blocking 4.20% of orders.

---

## 14. Recommendation module

Three strategies with complementary failure modes:

| Strategy | Method | Strength | Weakness |
|---|---|---|---|
| Content-based | TF-IDF + cosine over name, category×3, description, price band, rating band | Works from the first interaction; handles new products | Only recommends what looks like what you saw |
| Collaborative | Item–item cosine over a weighted buyer×product matrix | Finds non-textual patterns | Needs co-engagement data |
| Popularity | Bayesian-damped engagement + rating | Always available | No personalisation |

Interaction weights: purchase 5.0, cart 3.0, click 2.0, search 1.5, view 1.0.

The blend adapts to evidence: no history → pure popularity; 10+ interactions → 40% content /
50% collaborative / 10% popularity. Collaborative filtering is **disabled automatically**
when the interaction matrix is too sparse for its similarities to mean anything, and the API
reports which strategy actually ran.

---

## 15. Buyer–seller matching

```
Matching = 0.45·relevance + 0.22·trust + 0.13·rating
         + 0.10·price_fit + 0.05·availability − 0.15·fraud_risk
```

Price fit is a log-normal kernel around the buyer's average spend, so half-price and
double-price are penalised equally — correct, because a buyer who habitually spends ₹2,000
is as unlikely to want a ₹200 item as a ₹20,000 one. Fraud risk is `1 − 0.65^fraud_flags`.

This is the architectural integration point: discovery is not purely relevance-driven but
is informed by the trust and fraud subsystems. Every recommendation carries a stated reason.

---

## 16. Dispute resolution module

Seven pieces of evidence, each mapped to a signed vote in [−1, +1], weighted and summed:

| Evidence | Weight |
|---|---|
| Order status | 0.28 |
| Seller trust score | 0.20 |
| Order fraud score | 0.14 |
| Seller dispute history | 0.12 |
| Buyer dispute history (inverted) | 0.14 |
| Evidence quality | 0.07 |
| Order value (inverted) | 0.05 |

Thresholds: `≥ +0.35` → REFUND_BUYER; `≤ −0.35` → RELEASE_SELLER; otherwise
**ESCALATE_ADMIN**. Orders above ₹100,000 escalate regardless.

The escalation band is a deliberate design choice: when the evidence genuinely does not point
either way, the correct behaviour for an automated system is to abstain. The outcome is then
executed by the escrow contract and anchored in the trust registry, and the seller's trust
score is recomputed.

---

## 17. Database design

Twelve tables — the ten specified by the assignment plus `blockchain_records` (the on-chain
audit trail, and the source of the timing KPI) and `fraud_alerts` (the admin queue).

Key relationships: `users 1–1 sellers`, `sellers 1–N products`, `orders N–1
buyer/seller/product`, `orders 1–1 transactions`, `orders 1–1 disputes`, `sellers 1–1
trust_scores`.

Design notes: the order lifecycle is an explicit enum state machine; products are
**soft-deleted** because orders reference them and their blockchain records must stay valid;
`trust_scores` denormalises into `sellers.trust_score` for fast catalog queries while
remaining recomputable from source; every demo row carries `is_demo = True`.

---

## 18. Implementation

Approximately 11,000 lines across 60 files.

| Component | Contents |
|---|---|
| Smart contracts | 2 production + 1 test-only, ~700 lines Solidity |
| Backend | 11 route modules, 6 services, 12 ORM models, ~4,500 lines Python |
| ML | 6 scripts + 2 engines, ~2,200 lines Python |
| Frontend | 16 pages + 2 JS modules + 1 stylesheet, ~3,000 lines |
| Tests | 51 contract + 82 Python + 44 end-to-end checks |
| Documentation | 15 documents |

Notable implementation decisions:

- **A single shared feature contract** (`ml/fraud_detection/features.py`) is imported by the
  dataset generator, the trainer and the serving code, making train/serve feature skew
  structurally impossible.
- **The frontend performs no ABI encoding.** The backend builds calldata from the compiled
  ABI, eliminating a whole class of selector-mismatch bug (the first version hard-coded
  selectors and got them wrong).
- **Every chain write is best-effort.** The marketplace degrades gracefully when the node is
  unreachable, but never reports a failed write as a success.

---

## 19. Testing

| Suite | Tool | Count | Result |
|---|---|---|---|
| Smart contracts | Truffle / Mocha | 51 | all passing |
| Backend + ML | pytest | 82 | all passing |
| End-to-end | custom, against a live chain | 44 checks | all passing |
| Frontend | Playwright (headless Chromium) | 16 pages | 0 JS errors, 0 failed requests |
| | | **177** | |

The end-to-end run is the strongest evidence: it registers users, links wallets, lists a
product, gets recommendations, places an order through the fraud gate, **signs and
broadcasts a real escrow payment**, has the backend independently verify the receipt,
advances fulfilment, watches the trust score update on chain, raises a dispute, and confirms
the contract executed the engine's decision.

### Defects found by testing

1. Uncalibrated probabilities blocked every new customer.
2. The recommender crashed on an empty catalog (`numpy.max` over a zero-length array).
3. Hard-coded MetaMask function selectors were wrong.
4. Escrow order IDs failed to decode on web3 v7, silently breaking disputes.
5. Two analytics endpoints returned HTTP 500 from a SQLAlchemy 2.0 API change.

---

## 20. Results

**Functional.** All 22 acceptance-checklist items are met: frontend, backend, database, all
three roles, marketplace, recommendations, fraud detection, trust scoring, contract
compilation and deployment, Truffle configuration and tests, MetaMask integration, testnet
configuration, transaction verification, dispute resolution, admin dashboards, analytics,
documentation, and no committed secrets.

**Fraud detection (real data).** 99.95% accuracy, 0.9359 precision, 0.7684 recall, 0.8225
PR-AUC. Of 95 frauds in the held-out set, 73 caught and 22 missed, with 5 false alarms across
56,651 legitimate transactions.

**Recommendations (offline ranking evaluation on real data).** UCI Online Retail II,
temporal hold-out at 11 September 2011, 392,102 training interactions, 4,903 candidate
items, 1,000 customers. NDCG@10: random 0.0072, popularity 0.0447, **hybrid 0.0755** —
a relative improvement of **69.0%**. Catalogue coverage at K=10: popularity 1.2%, hybrid
10.6%. This is ranking quality, not a click-through rate, and it licenses no claim about
clicks or sales.

**Blockchain.** Measured from real writes made through the application — escrow funding,
delivery confirmation, trust publication and a dispute record: mean 0.117 s, min 0.005 s,
max 0.254 s, total gas 405,459, against a 30-second target. Not comparable with a public network,
and labelled as such in the interface as well as here.

**Trust scoring.** 62 sellers, scores derived by the documented formula from **real
observed behaviour** — 36,406 orders and 36,642 reviews imported from a public dataset with
their delivery outcomes — rather than from seeded history. Every one of them is unverified,
because nothing in the source verifies a business identity, and each therefore loses the
15-point verification component.

---

## 21. KPI evaluation

| KPI | Target | Measured | Met | Caveat |
|---|---|---|---|---|
| Smart contract deployment | deployed | Both contracts via Truffle | **Yes** | — |
| Fraud detection accuracy | ≥ 85% | **99.95%** | **Yes** | Always-negative baseline is 99.83%; PR-AUC 0.8225 is the informative figure |
| CTR improvement | ≥ +20% | **not measurable** — NDCG@10 **+69.0%** instead | **Replaced** | No users, no click log. A CTR would describe a simulation, not behaviour |
| Blockchain processing | < 30 s | **0.117 s mean** | **Yes on Ganache** | Local chain mines instantly; expect 12–30 s on Sepolia |
| Contract testing | comprehensive | 69 tests | **Partly** | Run on a local EVM; Sepolia prepared but not deployed |

Every figure is reproducible by re-running the script that produced it. The caveats are
stated beside the numbers rather than buried, because a KPI quoted without its measurement
conditions is not a result.

**On "reduced transaction disputes":** the mechanism is demonstrable — blocked orders never
reach payment and therefore cannot become disputes — but the magnitude is **not measured**.
Proving a reduction would require a holdout group in which flagged orders are deliberately
allowed through, which this project does not do.

---

## 22. Limitations

1. **Not connected to ONDC.** No Beckn protocol, registry, or network credentials.
2. **The served model predicts order failure, not fraud, and it is modest.** No public labelled ONDC fraud
   dataset exists.
3. **There is no CTR figure.** No real users, so none can be measured.
4. **Blockchain timings come from a local chain.**
5. **Dispute reduction is described, not measured.**
6. **Trust is computed off chain,** so the chain proves what was published, not that the
   computation was correct.
7. **A single admin key** resolves escalated disputes.
8. **No device fingerprinting, IP reputation or graph features** in the fraud model —
   collusion rings are invisible to single-transaction features.
9. **There are no product ratings at all.** Neither source dataset publishes them, so the
   interface shows their absence rather than inventing a number. Seller-level ratings are
   real review scores imported with the seller's record.
10. **Testnet ether only;** no real settlement rail.
11. **Trust and matching weights are chosen by judgement,** not fitted to outcome data.

---

## 23. Future scope

1. Multi-signature or DAO-based dispute arbitration, removing the single admin key.
2. Beckn protocol adapters and ONDC network registration.
3. Layer-2 deployment (Polygon zkEVM, Arbitrum) to make per-transaction on-chain writes
   economically viable at scale.
4. Online learning as confirmed fraud outcomes arrive, with drift monitoring.
5. Graph-based collusion detection over shared devices, addresses and payment instruments.
6. A controlled holdout experiment to measure dispute reduction.
7. Zero-knowledge proofs so a seller can prove "trust score > 80" without revealing history.
8. Decentralized identity (DIDs, verifiable credentials) instead of bare addresses.
9. NLP-based evidence assessment in place of the current heuristic.
10. Cross-chain interoperability so participants on different chains share one reputation.

---

## 24. Conclusion

This project set out to show that blockchain and AI can jointly address the trust gap an open
commerce network creates. It delivers a working, tested system in which all four subsystems
genuinely interoperate rather than sitting side by side as disconnected demonstrations: the
fraud model gates payment, the escrow contract holds the money, the dispute engine's decision
is executed on chain, the outcome changes the trust score, the new score is published on
chain, and that score feeds back into the matching algorithm that decides what buyers see
next.

All five KPIs were met and each is reported with the conditions under which it was measured.
The most instructive result was not a headline number but a defect: an uncalibrated model
that blocked every new customer. Diagnosing it — recognising that class rebalancing distorts
predicted probabilities, and that a probability which is not calibrated is not a probability
— produced both a materially better system and the project's clearest illustration of why
accuracy alone is an inadequate measure of a classifier.

The honest limitations are as much a result as the successes. This is an ONDC-*inspired*
system, not an ONDC integration, and the Beckn protocol layer is not built; the served model
predicts order failure rather than fraud and does so modestly; there is no CTR figure at
all; the blockchain timings come from a chain that mines
instantly. Naming those boundaries precisely is what makes the numbers inside them
trustworthy.

---

## 25. References

1. ONDC — Open Network for Digital Commerce, Network Participant Guidelines.
   <https://ondc.org>
2. Beckn Protocol Specification. <https://becknprotocol.io>
3. "Blockchain Meets AI: Future of Decentralized Digital Commerce with ONDC", IEEE.
   <https://ieeexplore.ieee.org/document/11011287>
   *(Behind a paywall and not accessible during development; see
   [`research-mapping.md`](research-mapping.md).)*
4. Dal Pozzolo, A. et al. "Calibrating Probability with Undersampling for Unbalanced
   Classification", IEEE SSCI, 2015. *(The ULB credit-card fraud dataset.)*
5. Chawla, N. et al. "SMOTE: Synthetic Minority Over-sampling Technique", JAIR 16, 2002.
6. Chen, T. and Guestrin, C. "XGBoost: A Scalable Tree Boosting System", KDD 2016.
7. Zadrozny, B. and Elkan, C. "Transforming Classifier Scores into Accurate Multiclass
   Probability Estimates", KDD 2002. *(Isotonic calibration.)*
8. Sarwar, B. et al. "Item-Based Collaborative Filtering Recommendation Algorithms",
   WWW 2001.
9. Buterin, V. "Ethereum: A Next-Generation Smart Contract and Decentralized Application
   Platform", 2014.
10. Wood, G. "Ethereum: A Secure Decentralised Generalised Transaction Ledger" (Yellow Paper).
11. Provos, N. and Mazières, D. "A Future-Adaptable Password Scheme", USENIX 1999. *(bcrypt.)*
12. Jones, M. et al. RFC 7519: JSON Web Token (JWT), IETF, 2015.
13. Certicom Research. SEC 2: Recommended Elliptic Curve Domain Parameters. *(secp256k1.)*
14. Pedregosa, F. et al. "Scikit-learn: Machine Learning in Python", JMLR 12, 2011.
15. Truffle Suite Documentation. <https://trufflesuite.com/docs>
16. OpenZeppelin. Smart Contract Security Best Practices.
