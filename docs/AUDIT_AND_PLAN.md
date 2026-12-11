# Combined audit and implementation plan

> **Status update, 24 September 2026.** Everything in §3 and phases 7–10 of §6 has since
> been done: the simulated CTR study and the generated fraud dataset were deleted, the
> order-risk model was rebuilt on real Olist outcomes, the interface was rebuilt on a design
> system under the name **Vipani**, and the documentation was reconciled. The two items
> still outstanding are the ones deferred by decision: **the ONDC/Beckn layer** and
> **Sepolia deployment**. Current numbers are in [`kpi-results.md`](kpi-results.md).

**Scope.** This audit covers both mandates together: the functional requirements
(ONDC/Beckn, blockchain, AI/ML, smart contracts, security, testing, deployment)
and the product-quality requirements (visual design, UX, branding). Neither is
allowed to weaken the other. Where the two pull in different directions — and
they do, in two specific places — the conflict is named here rather than
resolved silently.

Audit date: 2026-09-24. Everything below was read from the repository or
produced by running it; no figure in this document is an estimate.

---

## 1. What is already implemented

### 1.1 Smart contracts — implemented and tested

| Contract | Responsibility | State |
|---|---|---|
| `TrustRegistry.sol` | seller registration, trust score publication, transaction outcomes, dispute outcomes, fraud events | complete |
| `MarketplaceEscrow.sol` | create order, fund, confirm delivery, release, refund, dispute state, arbiter resolution, timeout auto-release | complete |
| `test/GasBurner.sol` | adversarial contract used to prove the reentrancy and gas-griefing defences | complete |

61 contract tests across `trust_registry.test.js` (25), `marketplace_escrow.test.js`
(36) and `sepolia_smoke.test.js` (8). Access control, reentrancy, pull-payment
withdrawal, double-spend of an evidence hash, and unauthorised trust writes are
all covered by tests that assert the revert.

Deployment: Truffle migrations run against Ganache (chain id 1337). Sepolia
configuration, preflight script and Windows deployment guide exist and are
ready; **the contracts have not been deployed to Sepolia**, and nothing in the
repository claims otherwise.

### 1.2 Backend — implemented

FastAPI + SQLAlchemy 2.0. Routers: `auth`, `products`, `orders`, `blockchain`,
`recommendations`, `fraud`, `trust`, `sellers`, `disputes`, `analytics`,
`admin`, `data-sources`. 124 backend tests pass.

Security work completed in Phase 2 and documented in `docs/PHASE2_SECURITY.md`:
bcrypt cost 12, JWT HS256 with a startup check that refuses the default secret,
login rate limiting, wallet ownership proved by an EIP-191 signature over a
server-issued nonce, and — the important one — a five-point check that binds a
submitted escrow transaction to the order it claims to pay for (order
reference, buyer wallet, seller wallet, amount, funded status), plus a
one-use guard on evidence hashes.

### 1.3 AI — fraud detection

**Track A (real data, real result).** Credit Card Fraud Detection (ULB /
Worldline, 2013), 283,726 rows, 473 fraud rows (0.167%). Split before fitting;
scaler and SMOTE fitted on the training fold only; the test fold keeps its
natural fraud rate.

| Model | Accuracy | Precision | Recall | F1 | ROC-AUC | PR-AUC |
|---|---|---|---|---|---|---|
| Logistic Regression | 0.9749 | 0.056 | 0.874 | 0.105 | 0.9658 | 0.6851 |
| Random Forest | 0.9993 | 0.794 | 0.811 | 0.802 | 0.9794 | 0.8103 |
| **XGBoost (selected)** | **0.9995** | **0.936** | **0.768** | **0.844** | 0.9746 | **0.8225** |

The majority-class baseline scores 0.9983 accuracy by predicting "never fraud",
which is why PR-AUC and recall carry the decision and accuracy does not. The
85% accuracy KPI is met, and the report says plainly that meeting it is close to
meaningless on a dataset this imbalanced.

**Track B (the marketplace model) is trained on simulated data** and is
labelled as such in its own metrics file. It is the model the live `/api/fraud`
endpoint serves. See §3.

### 1.4 AI — recommendation, and the CTR question

The hybrid engine (TF-IDF content similarity + item-item collaborative
filtering + Bayesian-damped popularity, blended by history length and re-ranked
by a documented matching score) is implemented and served.

The simulated CTR study has been replaced by an **offline ranking evaluation on
real purchase histories** — UCI Online Retail II, temporal hold-out at
2011-09-11, models fitted on the earlier 80% of the timeline only, 392,102
training interactions, 4,903 candidate items, 1,000 customers evaluated
(ground truth: test-period items the customer had never bought before):

| Ranker | K | Precision@K | Recall@K | MAP@K | NDCG@K | Hit rate@K |
|---|---|---|---|---|---|---|
| random | 10 | 0.0070 | 0.0021 | 0.0022 | 0.0072 | 0.062 |
| popularity | 10 | 0.0410 | 0.0175 | 0.0177 | 0.0447 | 0.287 |
| **hybrid** | 10 | **0.0652** | **0.0328** | **0.0343** | **0.0743** | **0.377** |

NDCG@10 is **+66.2% relative to the popularity baseline**. Catalogue coverage@10:
popularity 0.012, hybrid 0.106 — the hybrid surfaces roughly nine times as much
of the catalogue.

This is a ranking-quality measurement, not a click-through rate, and it is
labelled that way everywhere it appears. A real CTR needs live users and a
click log; there are none.

### 1.5 Real data layer (Phase 3, just completed)

| | |
|---|---|
| Products | 5,614 — 5,612 from public datasets, 2 labelled `TEST LISTING` |
| Sellers | 62 — 61 dataset participants, 1 labelled demo seller |
| Orders / disputes / chain records | 0 — created only by real use of the application |

Every record carries `source_type`, `source_name`, `source_id`, `source_url`,
`source_license`, `retrieved_at` and `is_demo`. Every dataset ingestion writes
an audit row with the SHA-256 of the exact file read and its row counts, and
that record is published at `/api/data-sources` and on a `/data-sources.html`
page. The old seed script — which invented 130 products, 240 orders, 20 disputes
and 720 recommendation impressions with a coin-flip click rate — is gone, and a
test now fails if anything like it comes back.

Seller trust for an imported participant is computed from that seller's real
delivery record (delivered, cancelled, late, review scores) and is shown as
observed behaviour imported from a dataset, never as this marketplace's own
trade. Imported prices keep their source currency (GBP, BRL) rather than being
printed behind a rupee sign.

### 1.6 Frontend — functionally complete, visually not

18 pages. MetaMask connection, network display, signature request, escrow
funding, transaction hash and status all work against real deployed contracts.
Buyer, seller and admin areas all exist and are wired to live APIs.

---

## 2. What is missing

### 2.1 The ONDC/Beckn layer — the largest functional gap

Nothing in the repository implements the protocol. There is no BAP, no BPP, no
gateway, no `context` envelope, no `search`/`on_search`/`select`/`on_select`/
`init`/`on_init`/`confirm`/`on_confirm`/`status`/`on_status`, no registry
`lookup`, no request signing, no IGM issue lifecycle. The application is
currently a marketplace with blockchain and AI attached — which is exactly the
thing the brief says not to build.

### 2.2 Product-quality gaps against the UI/UX mandate

Measured against §13 of the second brief, the current interface fails on:

- **Brand.** The product is called "ONDC Blockchain-AI". There is no product
  identity.
- **Landing page.** The hero is the project description, followed by an
  academic disclaimer block. §13.6 forbids exactly this.
- **Technical overload.** Product cards carry a `Trust 79` badge and a data-source
  badge. §13.3 and §13.8 say a card should carry image, name, price, rating,
  seller, delivery and a buy action, and that trust belongs on the seller and
  detail views.
- **Navigation.** No Explore, no Categories, no Wishlist, no Cart.
- **No cart and no checkout flow.** Buying is a quantity box on the product
  page. §13.11 asks for delivery address, order summary, seller, estimated
  delivery, total, then "Confirm & Pay".
- **No order tracking timeline** (§13.12).
- **No transaction details view** as a designed surface (§13.13); the data is
  present but rendered as a definition list.
- **Dispute flow is a form, not a support workflow** (§13.14).
- **Tables everywhere.** Six of the eighteen pages are primarily raw tables.
- **No design system.** 331 lines of CSS, no spacing scale, no motion, no
  systematic empty / loading / hover / disabled states.
- **Responsiveness is untested** below tablet width.
- **No product imagery**, and this one is a genuine constraint rather than an
  oversight — see §3.5.

### 2.3 Other gaps

- ~~Blockchain latency is measured on Ganache only.~~ **Closed 5 Nov 2026.**
  Measured on Sepolia over 8 writes: mean 10.48 s, max 14.41 s, all under 30 s.
- ~~No Sepolia deployment.~~ **Closed 5 Nov 2026.** `TrustRegistry` at
  `0xeb3812Ea7679e238d61A25C6d4ed4aA74176dbc7` and `MarketplaceEscrow` at
  `0xD62b93B5C0552dB5AFD00ED9dd280BC82804e052`, chain id 11155111, with the
  8-test smoke suite passing against them.
- No frontend tests.
- The documents the brief names by filename (`ARCHITECTURE.md`, `DATASETS.md`,
  `SMART_CONTRACTS.md`, `ML.md`, `SECURITY.md`, `TESTING.md`, `DEPLOYMENT.md`)
  exist under different names and need to be reconciled.

---

## 3. What needs replacing or fixing

### 3.1 Delete the simulated CTR study
`ml/recommendation/evaluate_ctr.py` and `ml/reports/ctr_evaluation.json`
produce a click-through rate from a simulated user population. No real person
clicked anything, so the number measures nothing. It is replaced by the offline
ranking evaluation in §1.4. *(The API and admin dashboard have already been
switched over; the script and its report file are still on disk and should be
removed.)*

### 3.2 Replace or retire the simulated fraud model
`ml/fraud_detection/generate_marketplace_dataset.py` generates 60,000 synthetic
marketplace transactions with a hand-written fraud rule, and
`train_marketplace.py` trains the live model on them. The metrics from a model
trained on invented labels describe the invention, not fraud. Two honest
options: engineer real fraud-proxy labels from a public dataset, or keep the
credit-card model as the only reported fraud result and describe the
marketplace model as a rule-based risk gate rather than a trained classifier.
**This needs a decision.**

### 3.3 Fix the documents that quote dead numbers
`README.md`, `docs/kpi-results.md`, `docs/DATA_AUDIT.md`, `docs/final-report.md`,
`docs/test-results.md` and the recorded execution video all quote the old seeded
figures (130 products, 240 orders, 20 disputes) and the withdrawn CTR claim.

### 3.4 Move technical information off the shopping surfaces
Trust badges, source badges and risk figures come off the product cards and move
to the seller view, the product detail page's trust panel, and the transaction
details view. The information stays in the product — it stops being the first
thing a shopper sees.

### 3.5 The product image problem — a real constraint, needing a decision
§13.1 and §13.8 ask for high-quality product imagery. Neither dataset ships
images: Online Retail II has descriptions only, Olist publishes anonymised
product ids with no titles and no photos. Scraping a retailer for pictures is
forbidden by the first brief, and pairing a real dataset item with a stock photo
of a different object would be a fabricated product. The options are a
typographic/pattern card system designed to look deliberate without photos, or a
licensed open image set used as clearly decorative category art. **This needs a
decision.**

---

## 4. Proposed architecture

### 4.1 The ONDC layer (new)

```
backend/app/ondc/
    context.py       # the 13-field Beckn context envelope, validated
    signing.py       # Ed25519 + BLAKE-512 request signing and verification
    registry.py      # local registry: subscribe / on_subscribe / lookup
    gateway.py       # BG: broadcasts search to BPPs, collects on_search
    bap.py           # buyer app: search/select/init/confirm/status callbacks
    bpp.py           # seller app: catalogue, quote, order, fulfilment
    catalogue.py     # Catalog -> Provider -> Items / Fulfillments / Locations
    igm.py           # issue / on_issue dispute lifecycle
    schemas.py       # Beckn Core 1.1.1 payload models
```

Three participants run locally as separate FastAPI routers with their own keys
and registry entries — the existing marketplace becomes one BPP, the buyer UI
becomes the BAP, and a gateway sits between them. Requests are genuinely signed
and genuinely verified; the honest limitation is that the registry is local,
because ONDC's own registry needs a whitelisted FQDN, a CA-issued certificate
and human approval that no academic project can obtain. That limitation is
stated in the UI and the documentation, and the project never claims network
certification.

AI and blockchain attach to this flow rather than sitting beside it:
`on_search` results are ranked by the recommender with the on-chain trust score
as a ranking feature; `confirm` is gated by the fraud model; `confirm` writes
the escrow transaction; fulfilment completion updates the trust score on chain;
an IGM issue drives the dispute contract.

### 4.2 The product layer (new)

```
frontend/
    css/tokens.css        # colour, type, spacing, radius, shadow, motion scales
    css/components.css    # buttons, cards, inputs, badges, modals, states
    js/ui/                # component builders shared by every page
    pages/                # rebuilt against the token system
```

A single design system, a real product name and wordmark, a landing page that
sells shopping rather than architecture, a cart and a checkout, an order
timeline, and a transaction details view that is a designed surface. The
academic framing moves to an About page and the documentation.

---

## 5. Dataset choices and sources

| Dataset | Licence | Used for | Status |
|---|---|---|---|
| **UCI Online Retail II** — Chen, D. (2012), doi:10.24432/C5CG6D | CC BY 4.0 | Catalogue for one network participant (4,903 items); real user-item interactions for the offline ranking evaluation | In use |
| **Olist Brazilian E-Commerce** — Olist & Sionek (2018) | CC BY-NC-SA 4.0 (non-commercial) | 60 seller participants, 709 catalogue items, and real delivery/review performance feeding trust scores | In use |
| **Credit Card Fraud Detection** — ULB / Worldline (2013) | ODbL 1.0 | Fraud classifier, Track A | In use |
| ~~`marketplace_transactions_SIMULATED.csv`~~ | n/a — generated | Track B fraud model | **To be replaced or retired (§3.2)** |
| ~~Amazon Reviews 2023~~ | no declared licence | — | Excluded on licence grounds |
| ONDC production transaction data | — | — | Does not exist publicly. Modelled locally and labelled as such. |

Every one of these is fetched at ingestion time, checksummed, and recorded with
its licence and row counts at `/api/data-sources`. Mapping to the ONDC use case:
Online Retail II supplies a real catalogue and real repeat-purchase histories
(discovery and ranking); Olist supplies real multi-seller delivery outcomes
(trust scoring); the credit-card set supplies a real, properly imbalanced fraud
problem (risk screening). None of them is ONDC data, and nothing in the project
says otherwise.

---

## 6. Implementation phases

Phases 1–3 are complete. What follows is the remaining work.

| Phase | Work | Gate |
|---|---|---|
| **4** | ONDC/Beckn core: context envelope, signing, local registry, BAP/BG/BPP routers, catalogue mapping, full `search → confirm → status` lifecycle | protocol tests pass; a signed search reaches a BPP and returns a valid `on_search` |
| **5** | AI and blockchain on the ONDC flow: rank `on_search` with trust as a feature, gate `confirm` with the fraud model, escrow on `confirm`, trust update on fulfilment | integration test walks the whole flow |
| **6** | IGM dispute semantics: `issue`/`on_issue` mapped to the dispute contract | dispute tests pass end to end |
| ~~**7**~~ | ~~Design system and brand~~ | **Done** — tokens, components, states, motion; the product is called Vipani |
| ~~**8**~~ | ~~Product experience rebuild~~ | **Done** — 21 pages, verified in a browser at 390/768/1380 px with no console errors and no overflow |
| **9** | Sepolia deployment and a real latency measurement on a public testnet | deferred by decision. The fraud-model half is **done** — see §3.2 |
| ~~**10**~~ | ~~Documentation reconciliation and a fresh execution video~~ | **Done** — no document quotes a withdrawn number; the video is 4 min 44 s against the rebuilt system |

Each phase ends with its tests run and a short report, as before.

---

## Two decisions needed before Phase 4 starts

1. **The marketplace fraud model** (§3.2) — engineer real proxy labels, or
   retire the trained marketplace model and keep the credit-card result as the
   only reported fraud measurement.
2. **Product imagery** (§3.5) — a typographic/pattern card system, or licensed
   open images used as clearly decorative category art.
