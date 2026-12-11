# Phase 1 Audit — Blockchain + AI Enhanced ONDC

> **Status: historical.** This is the Phase 1 audit of the project as it stood before the
> security, data and interface work. It is kept as the record of what was found. For the
> current position see [`AUDIT_AND_PLAN.md`](AUDIT_AND_PLAN.md).


**Audit date:** 24 September 2026 · **Status: AUDIT ONLY — no code, data, model, contract or configuration was modified.**

Companion document: [`DATA_AUDIT.md`](DATA_AUDIT.md) holds the full data-layer
inventory and licence research. This document covers architecture, ONDC, AI,
blockchain, KPIs, UI/UX, security, risks and the implementation plan.

---

## 0. The three findings that matter most

**1. A buyer can confirm any order by paying one wei.** `POST /api/blockchain/record-transaction`
(`backend/app/routes/blockchain.py:75-139`) verifies that a transaction hash has a
real successful receipt and that it touched the escrow contract. It never checks
**who** escrowed, **how much**, or **which order**. An attacker places a ₹500,000
order, calls `createOrder{value: 1 wei}` to an unrelated address, posts that hash,
and the backend marks the order CONFIRMED, decrements stock, and writes a
successful transaction to the seller's on-chain trust record. The same hash can
confirm unlimited orders. The helper that fixes this — `get_escrow_order()`,
`client.py:414-428`, returning buyer, seller, amount and status — **is already
written and called from nowhere.** `orders.py:250-265` has the same gap on escrow
release. This is the single most important defect in the project and it
undermines the central claim that on-chain verification protects the marketplace.

**2. The project has no ONDC protocol implementation at all.** Exhaustive grep for
`beckn`, `bap`, `bpp`, `on_search`, `subscriber_id`, `ed25519` returns **zero hits
in `.py`, `.js`, `.sol` and `.html`** — every hit is prose in `docs/` or
`README.md`. A "seller" is a profile row on a local `users` table; discovery is
`SELECT ... FROM products JOIN sellers`. `docs/ondc-context.md:27-30` states this
honestly and the disclaimer is enforced by a test — so the project is not
dishonest. But it is an ONDC-*inspired* marketplace, not an ONDC-*oriented*
architecture, and the assignment asks for the latter.

**3. The headline fraud KPI belongs to a model the application never loads.**
99.95% accuracy / PR-AUC 0.8225 is the XGBoost model trained on the real ULB
dataset. `config.py:105` hard-codes the served model to
`marketplace_fraud_model.joblib` — a LogisticRegression trained on 60,000
generated rows, operating at precision 0.490 / recall 0.581.

---

## 1. Current architecture

```
frontend/ (18 static pages, vanilla JS, no build step)
      |  fetch + JWT (sessionStorage)
      v
backend/  FastAPI, 11 routers, 50 endpoints
      |-- SQLAlchemy 2.0 -> SQLite (Postgres/MySQL configurable)
      |-- ml/  fraud model (joblib) + recommendation engine (in-process)
      |-- web3.py -> Ethereum (Ganache local; Sepolia configured, not deployed)
      v
blockchain/  TrustRegistry.sol + MarketplaceEscrow.sol (Truffle)
```

Single FastAPI process serves both the API and the frontend. One database. One
deployable unit. The backend makes **zero outbound HTTP calls** — verified:
`grep -rnE "requests\.|httpx|aiohttp|urlopen" backend/app/` returns nothing.

**Verified working:** 59 contract tests, 94 backend/ML tests, 44/44 end-to-end
checks, all passing on Ganache.

---

## 2. Assignment requirement mapping

| Requirement | Status | Evidence |
|---|---|---|
| Decentralised trust scoring | **Implemented** | `trust_service.py:91-150` (transparent formula) + `TrustRegistry.sol` |
| Blockchain transaction verification | **Implemented but bypassable** | `blockchain.py:75-139` — see finding 1 |
| Blockchain trust records | **Implemented** | `TrustRegistry.updateTrustScore`, real hashes |
| Smart contracts | **Implemented** | 669 lines of Solidity, 59 tests |
| Automated dispute resolution | **Implemented** | 7-factor engine, `dispute_service.py:59-67`, contract executes outcome |
| Blockchain audit trail | **Implemented** | `blockchain_records` table, admin ledger page |
| Ethereum testnet deployment | **NOT DONE** | Configured and validated; never deployed |
| Trust-scoring contract deployment | **Ganache only** | Not on a public testnet |
| Blockchain processing < 30 s | **Measured on Ganache only** | 0.015 s mean — instant mining, not a network measurement |
| AI fraud detection | **Implemented, synthetic training data** | served model trained on generated rows |
| Fraud accuracy 85%+ | **Met on real data by a model that is not served** | see finding 3 |
| Recommendation engine | **Implemented** | hybrid content + CF + popularity, adaptive weights |
| Buyer/seller matching | **Implemented** | `engine.py:298-330`, 6 weighted factors |
| CTR +20% | **Simulated, not measurable** | `evaluate_ctr.py` — a self-contained simulation; the uplift in the seeded DB is a hard-coded `random() < 0.34 vs 0.11` |
| AI integrated into the ONDC workflow | **Partially** | AI does gate the order flow; there is no ONDC workflow to integrate with |
| ONDC interoperable architecture | **NOT IMPLEMENTED** | see §3 |

---

## 3. Current ONDC implementation

| Concept | Reality |
|---|---|
| BAP / BPP roles | Prose only — `docs/ondc-context.md:15,16,54,55` |
| Gateway | Prose only |
| Registry / subscriber | Prose only; `TrustRegistry.sol` is a reputation ledger, not a participant directory |
| `search`/`select`/`init`/`confirm` | Absent; explicitly disclaimed at `ondc-context.md:27-30` |
| `context` object, `transaction_id`, `message_id` | Absent entirely |
| Ed25519 signed requests | Absent entirely |
| Multi-participant routing | Absent — no outbound HTTP anywhere |
| Catalogue aggregation | A single SQL join, `products.py:61-97` |
| Separate seller application | No — three pages of the same frontend, same DB |

The disclaimer is correct, enforced in `main.py:105-107` and asserted by
`test_marketplace.py:250-253`. Nothing here is overclaimed. It is simply absent.

---

## 4. Missing ONDC components, per the official specifications

Verified against **Beckn Core 1.1.1** (`beckn/protocol-specifications`, CC BY-NC-SA 4.0)
and ONDC's own developer docs.

**Actions.** BAP-initiated: `search, select, init, confirm, status, track, cancel,
update, rating, support`. BPP callbacks: the same names prefixed `on_`. ONDC
retail's mandatory core (per ONDC's log-validation utility, which is the
compliance gate they actually run): `search/on_search, select/on_select,
init/on_init, confirm/on_confirm, status/on_status`.

**The `context` envelope** — 13 fields in Beckn core: `domain, location, action,
version, bap_id, bap_uri, bpp_id, bpp_uri, transaction_id, message_id, timestamp,
key, ttl`. Note ONDC 1.x uses `core_version` plus flat `country`/`city` instead of
`version`/`location` — modelling Beckn core verbatim does **not** produce a valid
ONDC payload.

**Catalogue shape:** `Catalog → Provider → Items / Fulfillments / Locations /
Payments`, where `Item` references `fulfillment_ids`, `location_ids`,
`category_ids` as **id references into sibling arrays**. The current flat
`products` table is the largest structural gap.

**Discovery:** BAP sends `search` with no `bpp_id` → Gateway resolves candidate
BPPs via registry `lookup` → broadcasts → BPPs ACK immediately then POST
`on_search` asynchronously → Gateway relays to BAP. After discovery, `select`
onward go BAP↔BPP directly. The gateway must see only `context`, never PII.

**Signing:** `Authorization: Signature keyId="{subscriber_id}|{key_id}|ed25519",
algorithm="ed25519", created=…, expires=…, headers="(created) (expires) digest",
signature=…` where digest is **BLAKE-512** of the raw body and the signing string
is exactly `(created): …\n(expires):…\ndigest:BLAKE-512=…`.

**IGM** (dispute equivalent): `issue`/`on_issue` with a multi-round state machine —
open → processing → info-required loop → resolution **proposed** → buyer
**accepts** → resolved → closed, with GRO escalation and an LSP branch. The
current 4-state dispute model is a reasonable analogue but lacks the
info-required round trip, buyer acceptance and the escalation tier.

**What can be built locally and honestly, with no credentials:** separate BAP,
Gateway and 2+ BPP processes; the full async ACK + callback pattern; a correct
`context` envelope with real `transaction_id` persistence; gateway broadcast and
catalogue aggregation across participants; the Beckn catalogue schema; **real
Ed25519 + BLAKE-512 signing and verification with a local registry stub**,
NACKing on bad signatures; and the IGM state machine.

**What cannot be done at any price here:** registry participation (needs an FQDN
you own, a CA-issued SSL cert passing OCSP, and human whitelisting at
portal.ondc.org), the real `/on_subscribe` challenge, transacting with any real
participant, and any "ONDC-compliant" certification claim. **ONDC's own onboarding
doc marks `staging.registry.ondc.org` DECOMMISSIONED**, so there is no free tier.

**Licence warning:** five ONDC repos (`developer-docs`, `ONDC-RET-Specifications`,
`log-validation-utility`, `automation-specifications`, and by extension anything
vendored from them) carry **no licence at all** — cite and link, never copy files
in. `ONDC-Protocol-Specs` is CC BY-**ND** (no derivatives).
`reference-implementations` is MIT and is the only one safe to copy code from.

---

## 5. Current AI implementation

**Fraud.** Two models. Track A: XGBoost on the real ULB dataset, 33 features,
PR-AUC 0.8225 — **never loaded by the app**. Track B: calibrated LogisticRegression
on 60,000 generated rows, 22 features, isotonic calibration on a held-out fold
(Brier 0.0905 → 0.0227), thresholds chosen on the calibration fold (0.27 / 0.05) —
**this is what runs**. The methodology on Track B is genuinely good; the data is not.

Three serving defects: `is_new_device` is hard-coded `0` (`fraud_service.py:241`)
though it carried generative weight 0.85; the order is written to the DB *before*
it is scored (`orders.py:78-86`), inflating its own velocity features; and the
"reasons" shown to users are a hand-written rule cascade (`features.py:146-179`),
not model attribution.

**Recommendation.** Hybrid with adaptive weights by history length
(`engine.py:273-286`), Bayesian-damped popularity, item–item CF gated on
sufficient data, then a 6-factor matching re-rank. The architecture is sound.
**No ranking metrics exist** — Precision@K, Recall@K, NDCG, MAP, HitRate and
Coverage return zero grep hits across the repo.

**Trust.** Transparent five-component formula (35 transaction / 25 rating /
15 verification / 15 dispute / 10 fraud), explicit cold-start
(`trust_service.py:134-137`), per-factor breakdown returned by the API. The
formula is fine; one input (`average_rating`) is an average of
`random.uniform` values.

---

## 6. Current blockchain implementation

`TrustRegistry.sol` (301 lines): seller registration, transaction records with
replay guard, trust updates, dispute and fraud records, oracle access control.
`MarketplaceEscrow.sol` (368 lines): escrow custody, confirm/cancel/dispute/resolve,
reentrancy mutex, checks-effects-interactions, pull-over-push withdrawals,
`receive()` reverts.

Independently verified as genuinely present: the `nonReentrant` mutex on all five
payout paths, CEI ordering on every payout, no `tx.origin`, no unbounded loops, no
timestamp-dependent branching, access control on **every** state-changing function.

**No blockchain data is fabricated anywhere** — `client.py` returns `None` rather
than inventing a hash, and seeded orders carry `blockchain_hash = None`.

Contract-level gaps: no timeout on any path, so a disputed order's funds are
frozen permanently if the arbiter key is lost, and a seller who ships has no way
to ever collect without buyer or arbiter action (`createdAt` is stored but never
read); `_pay` forwards all gas, which defeats the pull-over-push fallback;
`recordDispute` and `recordFraudEvent` have no replay guard although
`recordTransaction` does.

**Privilege model:** `.env.example:80` recommends making the backend signer the
same key as the deployer, so one key becomes registry owner, oracle, escrow owner
and arbiter simultaneously. A compromise of that key means arbitrary dispute
outcomes, force-refund of any order, and forged trust scores. It cannot drain
funds to an arbitrary address — escrow money can only reach that order's recorded
buyer or seller, which is the contracts' strongest property.

---

## 7-8. Synthetic, generated and hardcoded data

Full detail in [`DATA_AUDIT.md`](DATA_AUDIT.md). Summary: `backend/scripts/seed.py`
is the only backend generator (`random` imported once, line 23, seeded 42) and
writes 51 users, 20 sellers, 130 products, 240 orders, 20 disputes, 720
recommendation events, ~510 interactions. Product names are adjective × noun from
12 hard-coded lists; seller names are `BRAND_WORDS[i] + category + " Traders"`;
ratings are `random.uniform(3.1, 4.9)`; the seeded CTR uplift is
`random() < (0.34 if relevant else 0.11)` (`seed.py:504`); the 240 fraud feature
vectors are manufactured *after* the label is chosen (`seed.py:349-366`).

Every generated artefact is labelled at source. **The labelling does not reach the
API or the UI** — only `GET /api/admin/users` and `GET /api/admin/products` expose
`is_demo`, and no Pydantic schema carries a provenance field.

---

## 9. KPI evidence — what is actually measured

| KPI | Claimed | Reality |
|---|---|---|
| 1 · Contract deployment | Met | **Ganache only.** Ganache is a local simulator, not an Ethereum testnet |
| 2 · Fraud ≥ 85% | 99.95% | **Real measurement on real data** — but of a model the app never loads. Reported with its 99.83% majority baseline, which is the honest way |
| 3 · CTR +20% | +57.02% | **Simulation.** No dataset, no users; the baseline arm shows the same 10 products to all 300 simulated buyers |
| 4 · Chain write < 30 s | 0.015 s | **Real measurement of a local chain with instant mining.** Says nothing about a public network |
| 5 · Testnet testing | 59 tests | **Real, on Ganache.** Not an Ethereum testnet |

---

## 12. UI/UX problems

**Tier 1 — these cause the "college project" reaction**

1. **No product images anywhere in the frontend.** `grep -riE "<img|alt="` returns
   zero. The data model has `image_url`; `seed.py:261` sets it to `None`, the
   seller form has no image field, and `UI.productCard` draws
   `name.charAt(0).toUpperCase()` on a 120px gradient (`app.js:348-351`). A pale
   blue rectangle with one capital letter, 24 times per page, is the dominant
   visual of the marketplace.
2. **The landing page sells the architecture, not the marketplace.** ~500 words, a
   24-line ASCII architecture diagram, an "Academic project" warning box above the
   fold, seeded credentials in plain text, three CTAs one of which is "API
   documentation" — and **zero products, prices or categories.**
3. **No cart, no checkout page, no address, no order tracking, no reviews.**
   Buying is one product at a time through a modal; shipping is a single free-text
   city pre-filled "Bengaluru"; "Ship" flips an enum and that is the whole
   fulfilment model.
4. **The product page is ~60% seller credit report** — trust breakdown table and
   keccak hash occupy more space than the product.
5. **"Pay with MetaMask" on the orders page does not pay.** `orders.html:151-154`
   toasts "Re-open the product page" and redirects to the catalog, ignoring the
   order id. Any buyer who closes the checkout modal has a permanently unpayable order.

**Tier 2 — polish**

No dark mode, no skeletons, no designed focus state, no spacing scale (`.mt` is
18px, `.mb` is 14px), 15 distinct font sizes in 331 lines of CSS, ~40 inline
`style=` attributes, 9-column `nowrap` tables with a breakpoint that only fixes
the navbar, sidebar appears and disappears between buyer pages, logged-out
visitors have no navbar route to the marketplace, filter/search state never
reaches the URL, no price-range filter.

**Tier 3 — correctness**

One unescaped interpolation in the checkout pipeline (`product-detail.html:183`,
`s.sub` from `err.message`); landing-page "average trust score" computed from a
capped 500-row fetch and shown as a platform stat; modals have no focus trap, no
Escape handler and no `role="dialog"`; toasts have no `aria-live`; `<th>` and
default badges fail WCAG AA at 4.35:1; literal `${""}` rendered into static HTML
(`fraud-demo.html:34`).

**What is already good and should be kept:** a real `esc()` helper applied at 151
of 146 `innerHTML` sites, working pagination, proper `₹` formatting with Indian
digit grouping, functional empty states, correct form labels on most pages, and
genuinely honest provenance copy on the admin analytics pages.

---

## 13. Security problems

| Severity | Finding | Location |
|---|---|---|
| **High** | Escrow payment accepted without verifying buyer, amount or order reference; one 1-wei transaction can confirm unlimited orders | `blockchain.py:75-139` |
| **High** | `JWT_SECRET` falls back to a default published in this repo, with no production guard → admin token forgery | `config.py:47` |
| **High** | No rate limiting or account lockout anywhere, including login | repo-wide |
| Medium | Escrow release accepts any escrow transaction, not this order's `confirmDelivery` | `orders.py:250-265` |
| Medium | Wallet address claimable at registration; `wallet_address` has no DB uniqueness constraint | `auth.py:33`, `models.py:119` |
| Medium | No signature challenge proving wallet ownership | `auth.py:89` |
| Medium | Fraud model and its thresholds queryable unauthenticated → gate evasion | `misc_routes.py:149,155` |
| Medium | No timeout on disputed or unconfirmed escrow orders; funds lockable forever | `MarketplaceEscrow.sol:220-232` |
| Medium | `_pay` forwards all gas, defeating the pull-over-push fallback | `MarketplaceEscrow.sol:312-318` |
| Medium | Password policy is length-only; 12-hour non-revocable tokens | `schemas.py:35`, `config.py:49` |
| Low | Negative `limit` bypasses the row cap → full table dump | `blockchain.py:264-277` |
| Low | No replay guard on `recordDispute` / `recordFraudEvent` | `TrustRegistry.sol:217,238` |
| Low | Path containment via `str.startswith` (not currently exploitable) | `main.py:141-148` |
| Design | Backend signer defaults to being the contract owner | `.env.example:80` |

**Verified clean:** no secret committed anywhere; no API returns key material;
SQL injection defence is ORM-only with a regression test; object-level
authorisation enforced on every route that needs it; ADMIN self-registration
blocked at the schema layer; the global exception handler leaks nothing.

**Dependencies:** all 22 Python packages are unpinned `>=` with no lockfile —
including `web3>=6.20`, which straddles a known-breaking major the code already
carries shims for. `truffle`, `ganache` and `@truffle/hdwallet-provider` are all
**sunset by ConsenSys and unmaintained**; the last of those handles the deployer
private key. The assignment mandates Truffle, so this is a documented risk rather
than something to change.

---

## 14. Risks

| Risk | Impact | Mitigation |
|---|---|---|
| Real datasets change the marketplace's character (Brazilian sellers, UK giftware, anonymised IDs) | The demo looks less like an Indian ONDC marketplace | Model real data as **network participant catalogues**, keep Indian categories where the source allows, label every source in the UI |
| Replacing the served fraud model changes the KPI 2 headline | A named KPI may no longer read "met" | Report both tracks side by side with their data provenance |
| The CTR KPI cannot be honestly met offline | A named assignment KPI moves to "not measurable" | Report Precision@K / NDCG@K / MAP@K as the real result; restate CTR as requiring live deployment |
| Building a real BAP/BG/BPP network is a large change | Could destabilise a working system | Build alongside, keep the current path working, migrate the UI last |
| Sepolia deployment depends on faucet ether | Blocks KPI 1/4/5 | Already prepared; needs a funded test wallet |
| Unpinned dependencies | A `pip install` could break the build before the viva | Pin versions early |

---

## 15. Implementation plan

Each phase ends with: what changed, files changed, data sources used, tests run,
actual results, remaining issues, limitations. All 197 existing tests must stay
green at every phase boundary.

**Phase 2 — Security and integrity fixes** *(recommended first — nothing else is
worth building on top of a bypassable verification path)*
Bind escrow verification to buyer, amount and order reference using the existing
`get_escrow_order()`; same for escrow release; fail startup on a default
`JWT_SECRET`; rate-limit auth; add `unique=True` on `wallet_address` plus an
EIP-191 signature challenge; authenticate the fraud endpoints; clamp the negative
`limit`; add replay guards to `recordDispute`/`recordFraudEvent`; add an escrow
timeout path. Tests for each.

**Phase 3 — Real data layer**
Ingestion pipelines with provenance (`source_type`, `source_name`, `source_id`,
`source_url`, `retrieved_at`, `licence`, `is_demo`) on every record; provenance
surfaced through the schemas and the UI; `docs/data-provenance.md`.

**Phase 4 — ONDC network architecture**
Separate BAP / Gateway / 2+ BPP services; Beckn `context` envelope; async ACK +
callback; registry stub with `lookup`/`subscribe`/`on_subscribe`; real Ed25519 +
BLAKE-512 signing verified end to end; catalogue in Beckn `Provider`/`Item` shape;
`search/select/init/confirm/status` lifecycle.

**Phase 5 — AI on the ONDC flow**
Ranking across aggregated multi-participant catalogues; real offline ranking
metrics; fraud model decision on the real feature path; fix `is_new_device` and
the pre-flush counting skew; explanations traceable to model inputs.

**Phase 6 — Blockchain on the ONDC flow**
Trust and escrow bound to the ONDC transaction lifecycle; IGM-shaped dispute
states mapped onto the escrow contract.

**Phase 7 — UI/UX redesign**
Product imagery, cart, checkout, addresses, tracking; design tokens, dark mode,
focus states, mobile layout; explanatory prose moved to an About/Architecture
page; data-source labels on records.

**Phase 8 — Sepolia deployment** *(needs your funded test wallet)*

**Phase 9 — KPI measurement** with every figure labelled REAL MEASUREMENT /
OFFLINE DATASET EVALUATION / SIMULATION / DEMO.

**Phase 10 — Documentation and final audit.**

---

## Decisions needed before Phase 2

1. **Order of work** — I recommend security first, then data, then ONDC.
2. **The CTR KPI** — accept offline ranking metrics in place of a simulated CTR?
3. **Dataset choices** — see `DATA_AUDIT.md` §2.
4. **Scope of the ONDC build** — full local BAP/BG/BPP network, or protocol
   envelope and signing on the existing single service?

**No repository file has been modified. Awaiting approval.**
