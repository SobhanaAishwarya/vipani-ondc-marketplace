# Test results

All three suites, last run on the development machine against a **local Ganache
chain (chain id 1337)**. Ganache is a local Ethereum simulator, not an Ethereum
testnet; every figure below is labelled accordingly.

Last full run: **24 September 2026**.

| Suite | Command | Result | Network |
|---|---|---|---|
| Smart contracts | `cd blockchain && npx truffle test --network development` | **69 passing** | Ganache |
| Backend + ML | `cd backend && python -m pytest tests -q` | **125 passing** | n/a |
| End-to-end system | `python backend/scripts/e2e_demo.py` | all checks passing | Ganache |
| Browser sweep | Playwright, every page × 3 roles × 3 widths | **no console errors, no horizontal overflow** | — |
| | | **194 automated tests** | |

The backend count rose from 111 to 125 with the provenance suite
(`test_provenance.py`, 13 tests) and the rewritten risk-model tests. Several of
them exist to guard honesty rather than correctness — one fails if the seed
script ever invents an order again, another if the order-risk model's output is
described as a fraud probability. The full breakdown is in
[`TESTING.md`](TESTING.md).

### Sepolia testnet status

```
SEPOLIA DEPLOYMENT : COMPLETE (5 November 2026, chain id 11155111)
SEPOLIA TESTING    : COMPLETE - 8/8 smoke tests passing against the live contracts
```

The 8-test Sepolia smoke suite (`blockchain/test/sepolia_smoke.test.js`, included
in the 69 above) runs against the **deployed** contracts with `.deployed()`
rather than building its own, so it exercises the same bytecode a user would hit.
Run with `npm run test:sepolia`, it writes measured timings to
`blockchain/build/sepolia-smoke-timings.json`; run against Ganache the same suite
writes `local-smoke-timings.json`, so the filename always names the network that
produced the numbers. Those two files are never averaged together: a local chain
mines instantly and a public one does not.

---


## Sepolia deployment — 5 November 2026

Both contracts are live on Ethereum Sepolia (chain id 11155111):

| Contract | Address | Gas used | Cost |
|---|---|---|---|
| `TrustRegistry` | [`0xeb3812Ea7679e238d61A25C6d4ed4aA74176dbc7`](https://sepolia.etherscan.io/address/0xeb3812Ea7679e238d61A25C6d4ed4aA74176dbc7) | 9,474,198 | 0.00095 ETH |
| `MarketplaceEscrow` | [`0xD62b93B5C0552dB5AFD00ED9dd280BC82804e052`](https://sepolia.etherscan.io/address/0xD62b93B5C0552dB5AFD00ED9dd280BC82804e052) | 12,066,961 | 0.00121 ETH |

Total 0.00215 ETH at 0.1 gwei. Compiled with solc 0.8.37, optimizer on, 200 runs,
evmVersion `paris`.

### Two things went wrong first, and both are worth knowing

**1. A guessed gas ceiling cost a real transaction.** `truffle-config.js` carried
`gas: 5500000` with the comment "Deployment costs ~1.5M gas per contract". That
figure had never been checked against Sepolia, where `TrustRegistry` actually
needs 9.47M. The first attempt failed with
[`contract creation code storage out of gas`](https://sepolia.etherscan.io/tx/0x66cf25e6a8a596944e6b464e34c989daeb6316342cb30b4553d3e59a403cb175)
and burned **the entire 5.5M ceiling** — an out-of-gas transaction still pays for
every unit it consumed. The fix was to delete the ceiling so the node estimates
per transaction; `eth_estimateGas` then predicted 9,550,557 and 12,163,668
against actuals of 9,474,198 and 12,066,961, within 1%.

**2. The wallet provider ignored the network's gas price.** Sepolia's base fee at
the time was **18 wei**. HDWalletProvider sent transactions at 2.5 gwei — its
default priority fee — roughly 140 million times the base fee. At that price the
deployment would have cost 0.054 ETH, more than a faucet grant, and the account
held 0.036. Setting `SEPOLIA_GAS_PRICE_GWEI=0.1` brought it to 0.00215 ETH.

The general lesson is the same in both cases: a constant written from an
assumption is a measurement that was never taken. `preflight_sepolia.py` now
computes the gas budget from the configured price instead of comparing against a
hard-coded 0.05 ETH.

### Smoke suite on Sepolia — 8 passing

Run against the deployed contracts with `npm run test:sepolia`:

| Test | Result |
|---|---|
| the deployed contracts exist on this network and answer calls | pass |
| registers a seller on the live network | pass |
| records a transaction and updates the trust score on chain | pass |
| records a fraud event in basis points | pass |
| rejects a replayed order reference on the live network | pass |
| rejects an out-of-range trust score on the live network | pass |
| takes custody of real testnet ether and releases it to the seller | pass |
| locks funds on dispute and executes the arbiter's resolution | pass |

**KPI 4 on a public network:** min 7.73 s, mean 10.48 s, max 14.41 s, all under
30 s. Timings in `blockchain/build/sepolia-smoke-timings.json`.

### Two more lessons from getting that suite to pass

**3. `truffle test` re-runs the migrations, whatever the suite looks like.**
This is a property of the command, not of `contract()` versus `describe()`.
Against Ganache it is free and gives each run a clean chain; against Sepolia it
redeployed both contracts on every run. Three runs produced three orphaned
contract pairs at a cost of roughly 0.00215 ETH each, and worse, each redeploy
silently moved the addresses out from under the documentation. The test script
now passes `--migrations_directory ./test-no-migrations`, an empty folder kept
for exactly this purpose.

A related trap: `truffle test` writes its compiled artifacts to a temporary
directory, so a migration it triggers updates `build/deployment.json` but NOT
`build/contracts/*.json`. The two files then name different contracts, and only
`build/contracts` is what the backend reads. Both summary files are now
generated from the artifacts so they cannot drift apart again.

**4. `gasMultiplier` is not honoured per-network in Truffle 5.11.5.**
`updateTrustScore` estimated at 35,244 gas and was sent with a 44,055 limit -
the default 1.25x margin - and ran out, twice, with identical fees both times.
Its real cost is 44,884, so the margin missed by 829 gas. Setting
`gasMultiplier: 2` in the network config changed nothing at all, which is how
we knew the option was being ignored. An explicit `gas: 15000000` ceiling fixed
it on the next run.

Why the estimate was short: `eth_estimateGas` runs against the latest mined
state, while the transaction executes one or more blocks later. A storage slot
that was warm at estimate time can be cold at execution, or a packed slot can
move from zero to non-zero - 20,000 gas instead of 5,000. On a local chain the
two states are identical and a 1.25x margin is always enough, which is why this
never appeared in 69 passing local tests.

---

### Do not run the full contract suite against Sepolia

`npm run test:sepolia` targets `test/sepolia_smoke.test.js` only. The two local
suites build fresh contracts with `.new()` in their fixtures — 61 tests' worth of
real deployments, which on a public network costs far more than a faucet
provides. Those suites prove EVM semantics and belong on Ganache.

---

## Smart contract tests (69)

`blockchain/test/trust_registry.test.js` (21) and
`blockchain/test/marketplace_escrow.test.js` (30).

### TrustRegistry

Deployment and ownership; seller registration including duplicate rejection, zero-address
rejection and out-of-range score rejection; oracle management; **a seller being blocked from
writing their own trust score**; transaction recording with success/cancel counters;
**replay rejection for a repeated order reference**; trust-score updates reporting the
previous value; dispute recording that increments only on open; fraud events in basis points
with range validation; ownership transfer.

### MarketplaceEscrow

Funding and locking; zero-value, invalid-seller, self-purchase and empty-reference
rejection; **stray ether rejected by `receive()`**; the happy path releasing to the seller;
buyer-only confirmation; **double-release prevention**; seller cancellation refunding the
buyer; **double-refund prevention**; disputes locking funds; buyer-only disputes;
refund / release / partial-split resolutions; invalid split rejection; **unauthorised
resolution blocked**; **duplicate resolution blocked**; arbiter appointment; **a real
reentrancy attack that fails**; the pull-over-push withdrawal fallback.

### Sepolia smoke suite (8)

`blockchain/test/sepolia_smoke.test.js`. Unlike the 51 tests above, which call
`.new()` in `beforeEach` and therefore redeploy the contracts for every test,
this suite exercises the **already-deployed** contracts through `.deployed()`.
That distinction is what makes it runnable on a public testnet: 8 transactions
rather than ~51 deployments.

It covers deployed bytecode being present and answering calls; a real signed
seller registration; a transaction record followed by a trust-score update;
a fraud event in basis points; replay rejection on a live network; out-of-range
score rejection; escrow taking custody of ether and releasing it, asserted
against the contract's own balance; and a dispute locking funds before the
arbiter resolves it. Every write is timed, and the suite **asserts** that each
confirms in under 30 seconds rather than merely reporting it.

---

## Backend and ML tests (134)

`backend/tests/test_auth.py` · `test_marketplace.py` · `test_ml_and_logic.py` · `test_chain_registration.py`

### On-chain seller registration (2, added 22 Sept)
A seller who was never registered in the TrustRegistry - every seeded seller, and every seller
after a fresh contract deployment - is registered on chain by the first chain write that
concerns them, so trust scores, transaction records and dispute records actually reach the
chain. Registration happens once and is not repeated. Found while recording the execution
video: before the fix, the UI flow silently skipped every TrustRegistry write for such sellers.

### Authentication and access control
Salted bcrypt hashing; plaintext never stored; malformed-hash handling; JWT round-trip;
**tampered tokens rejected**; registration and login; duplicate email; **ADMIN cannot
self-register**; seller registration validation; password length; **login failure does not
reveal whether the email exists**; buyers and sellers blocked from admin endpoints;
anonymous access blocked; wallet-address format validation; wallet uniqueness.

### Marketplace
Public catalog; search, category and trust filters; **SQL-injection payload treated as
literal text and the table survives**; seller context on product detail; 404s; seller CRUD
with soft delete; **a seller cannot edit another seller's product**; buyers cannot create
products; price validation.

### Orders and blockchain
The fraud gate running on every order; **an order never starts out paid**; server-side
amount computation; stock limits; sellers cannot buy their own products; buyers see only
their own orders; **an unrelated seller can neither list nor fetch a foreign order**;
**a fabricated transaction hash is rejected**; malformed hashes rejected by validation.

### Trust formula
Cold start lands near the neutral baseline; verification lifts a new seller; the score stays
within 0–100 under extreme inputs; **volume matters, not just success rate**; cancellations,
disputes and fraud flags each reduce the score; the fraud penalty decays; components sum to
the raw total; the formula is deterministic.

### Fraud model
The trained model is loaded (not the fallback); probabilities are always valid; **never
exactly 0% or 100%**; a risky transaction outscores a safe one; **a brand-new buyer's first
normal order is not blocked** (the cold-start regression test); high-risk assessments carry
human-readable reasons; the prediction label agrees with the risk band; the API matches the
service exactly; input validation.

### Recommendation engine
Content-based recommendations follow the buyer's category; cold-start buyers still get
results; **already-purchased items are not re-recommended**; scores are bounded and ranked;
the matching score rewards trust and punishes fraud flags; out-of-stock products excluded;
**an empty catalog is handled** (this test caught a real crash); similar products are content
neighbours; the popularity baseline is deterministic.

### Seller's right of reply
A seller can respond to a dispute raised against them; the response is stored with a
0x-prefixed keccak256 hash; **a detailed reply demonstrably moves the decision score toward
the seller**; only the named seller may respond (buyer and unrelated sellers get 403); a
seller may respond only once (409 on the second attempt); responses are length-validated.

### Seller profile and admin catalog
A seller can edit their own storefront; **renaming the business drops verification back to
PENDING** because the on-chain profile hash no longer matches; buyers cannot edit a seller
profile; the admin catalog lists every seller and product and is admin-only.

### Dispute engine
Weights sum to exactly 1.0; evidence quality rewards specificity; the thresholds leave a
genuine escalation band.

---

## End-to-end system test (48 checks)

`python backend/scripts/e2e_demo.py` — runs against the live backend and a real chain.

```
 1. Authentication and role-based access ................... 4/4
 2. Linking MetaMask wallet addresses ...................... 3/3
 3. Seller lists a product ................................. 2/2
 4. Recommendations and buyer-seller matching .............. 2/2
 5. Seller trust score (database + on-chain) ............... 1/1
 6. AI fraud gate blocks high risk, passes low risk ........ 2/2
 7. Order placement runs the fraud gate .................... 5/5
 8. Escrow payment signed as MetaMask would sign it ........ 3/3
 9. Backend independently verifies the transaction ......... 7/7
10. Fulfilment and on-chain trust update ................... 4/4
11. Dispute → decision engine → contract execution ......... 7/7
12. Admin analytics reflect the whole activity ............. 4/4
                                                           -----
                                            TOTAL          48/48
```

Selected real values from the run:

| Check | Observed |
|---|---|
| Escrow payment mined | block 136, gas 151,428 |
| Payment confirmation time | **0.025 s** (local Ganache) |
| Backend verification time | **0.0026 s** |
| Funds held by the escrow contract | 0.009996 ETH locked |
| Fabricated transaction hash | **rejected (HTTP 409)** |
| Trust score after a completed order | 46.25 → 51.35, on-chain 51, verified |
| Dispute decision | ESCALATE_ADMIN (score 0.0362) — funds correctly stayed locked |
| On-chain event types written | SELLER_REGISTERED, TRANSACTION_RECORDED, TRUST_SCORE_UPDATED, ESCROW_CREATED, DISPUTE_RECORDED |
| Blockchain KPI | 11 samples, mean 0.0473 s, max 0.081 s — all under 30 s |

---

## Frontend verification

All pages were loaded in a headless Chromium session with console-error capture:

| Page | Result |
|---|---|
| Landing | live stats render |
| Login / Register | authentication works, redirects by role |
| Products | 24 cards, 133 total, filters work |
| Product detail | trust breakdown + on-chain status render |
| Buyer dashboard | 6 recommendations, strategy label, order history |
| Orders / Disputes | cards render, modals open |
| Seller dashboard / products / orders | trust card, CRUD table |
| Admin overview / fraud / blockchain / disputes / analytics | all render with live data |
| Fraud sandbox | presets score correctly (0.0005 → LOW, 0.9995 → HIGH) |

**JavaScript errors: 0. Failed HTTP requests: 0.**

---

## Bugs this test suite actually caught

Worth mentioning in a viva — these were found by testing, not by inspection:

1. **Every brand-new buyer's first order was blocked.** Uncalibrated probabilities from a
   class-rebalanced model. Fixed with a dedicated calibration fold; now a regression test.
2. **The recommendation engine crashed on an empty catalog.** `numpy.max` over a zero-length
   array. A fresh marketplace would have returned HTTP 500.
3. **Hard-coded MetaMask function selectors were wrong.** Replaced by deriving them from the
   compiled ABI at runtime.
4. **Escrow order IDs were not decoded from receipts** on web3 v7 (changed `errors=` API),
   which silently broke the dispute flow.
5. **Two analytics endpoints returned HTTP 500** from a SQLAlchemy 2.0 `case()` API change.
6. **keccak256 hashes were stored without the `0x` prefix** while transaction hashes had it,
   so the two could never be compared cleanly. web3 v6 and v7 disagree on whether `.hex()`
   includes the prefix; a single `keccak_hex()` helper now normalises every hash.
