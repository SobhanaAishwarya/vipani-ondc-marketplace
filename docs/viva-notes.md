# Viva notes — every design decision in plain language

This is the document to read the night before the viva. Each section answers the question
an examiner is most likely to ask, in the order they are likely to ask it.

---

## First, the honest summary

Say this up front and the rest of the viva goes better:

> "This is an ONDC-**inspired** marketplace, not a connection to the real ONDC network.
> It runs on a local Ethereum test chain, or on Sepolia with test ether that has no
> monetary value. The fraud model is trained on a real public dataset for benchmarking and
> on a documented simulated dataset for the features a marketplace order actually has. The
> CTR improvement is measured in a simulated user study, not with real users. Every number
> in my report comes from a script that can be re-run."

Examiners are far more impressed by a student who knows the limits of their own work than
by one who overclaims and gets caught.

---

## WHY BLOCKCHAIN?

**The problem it solves:** a seller's reputation score that lives only in the marketplace's
own database can be edited by whoever runs that database. Buyers have to take the
marketplace's word for it. So do sellers, who have no recourse if their score is quietly
lowered.

**What the blockchain adds:** an append-only, timestamped, cryptographically signed record
that no single party can rewrite. Every trust-score change, transaction outcome, fraud event
and dispute resolution is written to a public contract, so a buyer can verify a seller's
history *without trusting the marketplace*.

**Be ready for the pushback: "isn't this just a slow database?"** Yes — for a single trusted
operator, a database is better in every way: faster, cheaper, easier. Blockchain earns its
place only when *multiple parties who do not trust each other* need to agree on shared state.
That is exactly ONDC's situation: it is an open network where many independent buyer apps and
seller apps interoperate, and no one of them should own everyone's reputation data.

**What it does NOT give you:** truth. The chain faithfully records whatever it is told. If
the marketplace computes a wrong trust score, the chain preserves the wrong score forever.
It provides *tamper-evidence*, not correctness.

---

## WHY SMART CONTRACTS?

A smart contract is code that runs on the blockchain, where everyone can read it and nobody
can change it after deployment.

This project has two:

**`TrustRegistry.sol` — the reputation ledger.** Records seller registration, transaction
outcomes, trust-score publications, disputes and fraud events. Access-controlled so only
authorised backend "oracles" can write, and a seller can never write their own score.

**`MarketplaceEscrow.sol` — the money.** This is the one that genuinely needs to be a
contract. When a buyer pays, the ether goes to the *contract*, not the seller. The contract
holds it until one of three things happens: the buyer confirms delivery (funds → seller),
the seller cancels (funds → buyer), or a dispute is resolved (funds go wherever the
resolution says).

**Why that matters:** the escrow rule is enforced by code that neither party can override.
The seller cannot take the money early. The marketplace cannot quietly keep it. The rule
is visible to everyone before anyone commits a single rupee.

---

## WHY A TRUST SCORE?

In a marketplace where you cannot inspect the goods and do not know the seller, you need a
compact signal of "how likely is this to go well?".

**The formula** (`backend/app/services/trust_service.py`, documented in
[`trust-scoring.md`](trust-scoring.md)) is a 0–100 score from five weighted components:

| Component | Max | What it measures |
|---|---|---|
| Transaction history | 35 | success rate **and** volume |
| Customer ratings | 25 | average star rating |
| Verification | 15 | VERIFIED / PENDING / UNVERIFIED |
| Dispute record | 15 | dispute rate and how often the seller loses |
| Fraud history | 10 | confirmed fraud flags, decaying heavily |

**Two design points worth defending:**

*Volume matters, not just success rate.* A seller with 2 perfect orders should not outrank
one with 400 orders at 97%. The transaction component is
`35 × (0.70 × success_rate + 0.30 × volume_factor)` where the volume factor is logarithmic,
so the first few orders count for a lot and the four-hundredth barely moves it.

*New sellers start at 50, not 0.* Starting everyone at zero makes it impossible for an
honest new seller to ever get a first order — a cold-start problem. 50 means "no evidence
yet", and as soon as real history exists the formula takes over entirely.

**How the chain is involved:** the score is computed off chain (it needs ML output and
rating data that do not belong on a public ledger) and then *published* on chain. The
product page shows both, and a green "Matches the blockchain" badge when they agree.

---

## WHY AI FRAUD DETECTION?

**Why not just rules?** You could write "block orders over ₹50,000 from accounts less than a
day old". Rules are easy to explain — and easy for a fraudster to probe and step around, and
they cannot weigh ten weak signals against each other. A model learns the *combination*: a
large order is fine from an established buyer, and suspicious from a new account on a new
device shipping to a different city at 3 a.m.

**What this project actually does:** logistic regression, random forest and XGBoost are
trained and compared; the model with the best precision-recall AUC is selected and served.

**The single most important thing to be able to say:**

> "The dataset is 0.17% fraud. A model that predicts 'legitimate' for everything scores
> 99.83% accuracy and catches zero fraud. That is why I selected on PR-AUC, not accuracy,
> and why I report precision, recall and F1 alongside it."

**The bug worth talking about** (examiners love a real debugging story): the first version
blocked *every* new buyer's first order. The cause was that class rebalancing inflates
predicted probabilities — the model learns in a world where fraud looks 28× more common than
it is. Fixing it needed a separate calibration fold and an isotonic calibrator. Brier score
went from 0.090 to 0.023, mean predicted probability went from 0.196 to 0.0354 against a
true rate of 0.0354, and the new buyer's order went from probability 1.00 (blocked) to 0.14
(allowed). See [`ML.md`](ML.md).

---

## WHY MACHINE-LEARNING RECOMMENDATIONS?

**The problem:** 5,614 listings and a buyer who will look at maybe ten. Showing the same
best-sellers to everybody wastes most of the catalog.

**The three strategies, and why all three are needed:**

1. **Content-based (TF-IDF + cosine similarity).** Each product becomes a vector over its
   name, category, description, price band and rating band. The buyer's taste profile is a
   weighted average of the products they engaged with (a purchase counts 5×, a view 1×).
   *Works from the very first interaction* — that is its job.

2. **Item-item collaborative filtering.** Build a buyer × product matrix, compute item-item
   cosine similarity, and recommend items co-engaged by similar buyers. *Finds patterns no
   text description reveals* — but needs enough overlapping data, so the engine checks
   density first and disables it when there is nothing to learn from.

3. **Popularity fallback.** Bayesian-damped, so a product with 2 ratings at 5 stars does not
   outrank one with 300 at 4.6. *Handles the cold-start buyer.*

The blend adapts: a buyer with no history gets pure popularity; one with rich history gets
40% content / 50% collaborative / 10% popularity.

**Then the matching re-rank** (the assignment's Section 16) multiplies relevance by
marketplace quality — seller trust, rating, price fit, availability — and subtracts fraud
risk. This is the step that connects the recommender to the trust system: a highly relevant
product from an untrustworthy seller gets pushed down.

Every card shows *why*: "Recommended because you frequently viewed Electronics".

---

## WHY METAMASK?

MetaMask is the browser wallet that holds the user's Ethereum keys.

**The critical point:** it means **this application never handles a private key**. The
browser asks MetaMask to sign; MetaMask shows the user what they are signing; the user
approves; MetaMask signs. The site learns the public address and, later, the transaction
hash. There is no code path by which it could learn the key, because MetaMask does not
expose keys to web pages at all.

If asked "how do I know your site isn't stealing keys?" — the answer is that it is not a
matter of trust, it is architecturally impossible through this interface.

**One neat implementation detail worth mentioning:** the frontend does no ABI encoding. The
backend builds the `createOrder` calldata from the compiled contract ABI and hands it over
ready-made, so a Solidity signature change can never leave the browser calling a function
that no longer exists. (The first version hard-coded the function selectors — and got them
wrong.)

---

## WHY TRUFFLE?

Truffle is the development framework for Solidity: compile, deploy (migrate) and test.

- `npx truffle compile` — Solidity → ABI + bytecode
- `npx truffle migrate` — deploys and **records the deployed address in the build artifact**
- `npx truffle test` — runs the JavaScript test suite against a real chain

That middle point is what makes the whole project hang together: the Python backend and the
frontend both read contract addresses out of `blockchain/build/contracts/*.json`. **No
address is hard-coded anywhere.** Redeploy and everything picks it up.

The assignment mandates Truffle, and it is the only contract toolchain used here.

*(Practical note: if `truffle compile` cannot download the Solidity compiler — a locked-down
network, for instance — this project installs `solc@0.8.37` from npm and
`truffle-config.js` points at it automatically.)*

---

## WHY AN ETHEREUM TESTNET?

Mainnet transactions cost real money. A testnet is a full Ethereum network with the same
rules, the same tooling and the same cryptography, but the ether is free from a faucet and
worth nothing.

- **Ganache (local)** — a chain on your own machine. Instant blocks, no internet, ten
  pre-funded accounts. This is the default so the project runs with zero setup.
- **Sepolia (public testnet)** — a real distributed network with ~12-second blocks and real
  mempool behaviour. Configured and ready; supply an RPC URL and a funded test account in
  `.env` and run `npx truffle migrate --network sepolia`.

**Be precise about the timing KPI.** The measured 0.012 s mean is on Ganache, which mines
instantly. It proves the *application* adds negligible overhead. It does **not** predict
Sepolia, where the block interval dominates and you should expect roughly 12–30 seconds.
Every measurement in this project records which environment produced it.

---

## WHY CRYPTOGRAPHIC HASHING?

Short version — the full treatment is in [`cryptography.md`](cryptography.md):

- **Passwords → bcrypt.** Deliberately slow and automatically salted. Not SHA-256, which is
  fast and therefore helps an attacker brute-forcing a stolen database.
- **Dispute evidence → keccak256.** The text stays private in the database; only the hash
  goes on chain. Later, re-hash the stored text: if it matches, the evidence was not altered.
  That is a commitment scheme.
- **Order references → keccak256.** Commits to an order without publishing internal ids, and
  gives the contract a stable key for rejecting replays.
- **Session tokens → HMAC-SHA256.** A user cannot edit their own JWT to claim
  `"role": "ADMIN"` without the server's secret.

---

## WHY ONDC?

ONDC (Open Network for Digital Commerce) is an Indian government-backed initiative to break
e-commerce out of closed platforms. Instead of a buyer being locked into one app's sellers,
any buyer app can discover any seller app across an open network.

**That openness creates exactly the problems this project addresses.** In a closed platform,
the platform vouches for its sellers. In an open network, a buyer app and a seller app may
have no relationship at all — so:

- **whose reputation system do you trust?** → a shared on-chain trust registry
- **who screens for fraud?** → an AI model at the transaction layer
- **who adjudicates a dispute** between parties on different apps? → escrow + a transparent
  decision engine

**State the limitation clearly:** this project implements an ONDC-*inspired* architecture.
It does not call ONDC APIs, does not implement the Beckn protocol, and is not registered on
the ONDC network. See [`ondc-context.md`](ondc-context.md).

---

## HOW DOES THE COMPLETE SYSTEM WORK?

Walk the examiner through one order:

1. **Buyer signs in.** Password checked against a bcrypt hash; the server issues a
   JWT carrying the user id and role.
2. **Buyer browses.** Every view is logged to `user_interactions` — this is what the
   recommender learns from.
3. **Recommendations.** The hybrid engine ranks the catalog, then the matching score
   re-ranks by trust, rating, price fit, availability and fraud risk. Each card shows why.
4. **Product page.** The seller's trust score is shown with its full five-component
   breakdown, the on-chain value, and whether the two agree.
5. **Buyer places the order.** The backend computes the amount server-side (never trusting
   the client), builds ~22 features from the buyer's and seller's real history, and runs
   the fraud model.
6. **The gate.** `p ≥ 0.27` → order blocked, status `FRAUD_FLAGGED`, an admin alert is
   created, and the fraud event is written to `TrustRegistry`. **No payment is requested.**
   Otherwise the order becomes `AWAITING_PAYMENT`.
7. **MetaMask.** The backend hands over the escrow address, the amount in wei and the
   ready-made calldata. MetaMask shows it; the buyer approves; MetaMask signs.
8. **Verification.** The browser reports the hash. The backend **does not believe it** — it
   fetches the receipt from the node and checks the transaction exists, succeeded, and hit
   our escrow contract. Only then does the order become `CONFIRMED`.
9. **Display.** Transaction hash, block number, contract address, network, gas and the
   measured confirmation time — all read from the receipt, plus an Etherscan link on Sepolia.
10. **Fulfilment.** Seller ships; buyer confirms. The trust score is recomputed from the new
    history and re-published on chain.
11. **Dispute.** Buyer raises one; funds stay locked in the contract. The decision engine
    weighs seven pieces of evidence and returns REFUND_BUYER, RELEASE_SELLER, or
    ESCALATE_ADMIN — with its reasoning shown. The escrow contract executes the outcome.
12. **Admin.** Overview, fraud alerts, the full on-chain audit trail, dispute queue and KPI
    analytics.

---

## Questions that catch students out

**"Show me where you could have faked a transaction hash."**
There is nowhere. Grep the codebase: no hash is ever constructed. Every hash originates in a
`web3` receipt. An unpaid order carries `blockchain_hash = None` rather than a
convincing fake, which is why the demo data looks *less* impressive than it could — that was
deliberate.

**"Your CTR improvement is 57%. Is that real?"**
No — it is a simulated offline study and it says so everywhere it appears. What makes it
meaningful rather than circular is that the simulated buyers' preferences are hidden from
the recommenders, both arms are scored on the same buyers, and position bias is modelled.
The 95% bootstrap CI on the paired difference is [+0.080, +0.096], which excludes zero
*within the simulation*.

**"Your fraud model has 49% precision. Isn't that bad?"**
On the simulated marketplace data, at the operating threshold, yes — roughly half of blocked
orders would be false alarms. That is the cost of catching 58% of fraud while blocking only
4.2% of orders. The right response is that this is a *tunable* trade-off, the threshold was
chosen to maximise F1 on a calibration fold, and a real business would choose it from the
relative cost of a missed fraud versus an annoyed customer.

**"What would you do next?"**
Confidence, not apology: multi-signature or DAO-based dispute arbitration instead of a
single admin key; a Layer-2 rollup to cut gas cost; real ONDC/Beckn protocol adapters;
online learning so the fraud model updates as confirmed fraud arrives; and a proper holdout
experiment to actually measure dispute reduction rather than just describing the mechanism.

---

## The three-minute demo script

1. Sign in as `buyer1@ondcdemo.in` — point at the personalised strip and read one "why".
2. Open a product — show the trust breakdown and the on-chain match badge.
3. Open `/risk-sandbox.html`, choose **Poor record, odd price** — the score rises and the model says which signals moved it.
   Choose **Ordinary order** — a low score, cleared.
4. Place a real order — add to cart, checkout in three steps, sign in the wallet, and watch
   the confirmation come back with a real transaction hash and block number.
5. Open the order — the delivery timeline and a receipt read back from the contract.
   Confirm delivery to release the escrow, or report an issue and follow the case.
6. Sign in as `admin@ondcdemo.in` — overview, order risk, the ledger with real gas and
   block numbers, and the insights page carrying the full offline ranking evaluation with
   its protocol and its limitations written out.
