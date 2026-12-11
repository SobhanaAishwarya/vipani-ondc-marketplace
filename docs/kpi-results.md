# KPI results

Every number on this page came out of a run that can be repeated with the
command beside it. Where a KPI could not be measured honestly, that is stated
instead of being filled in.

Last measured: 5 November 2026.

---

## Summary

| # | KPI from the brief | Target | Result | Met? |
|---|---|---|---|---|
| 1 | Smart contract deployment for trust scoring | deployed | `TrustRegistry` + `MarketplaceEscrow` deployed to **Ethereum Sepolia** and to Ganache, 69 contract tests passing | **Yes** |
| 2 | AI model achieving 85%+ accuracy in fraud detection | ≥ 85% | **99.95%** accuracy, PR-AUC 0.822 on real labelled fraud | **Yes** — but see the caveat below |
| 3 | Recommendation engine with improved CTR by 20% | +20% CTR | **Not measurable.** No real click log exists. Offline ranking quality instead: **NDCG@10 +69.0%** over the popularity baseline | **Replaced**, see KPI 3 |
| 4 | Blockchain transaction processing under 30 seconds | < 30 s | **10.48 s** mean, **14.41 s** slowest, over 8 real writes on **Ethereum Sepolia** | **Yes**, on a public network |
| 5 | Comprehensive testing on Ethereum testnet | testnet | Contracts live on Sepolia (chain id 11155111); 69 contract tests on a local EVM plus a live smoke suite against the deployed contracts | **Yes** |

---

## KPI 1 — Smart contract deployment for trust scoring

```
cd blockchain && npx truffle migrate --network development
npx truffle test --network development
```

| | |
|---|---|
| `TrustRegistry` | seller registration, trust publication, transaction outcomes, dispute outcomes, fraud events |
| `MarketplaceEscrow` | create, fund, confirm delivery, release, refund, dispute, arbiter resolution, timeout auto-release |
| Contract tests | **69 passing** (`trust_registry` 25, `marketplace_escrow` 36, `sepolia_smoke` 8) |
| Network | Ganache, chain id 1337 |

Trust scores are computed off chain and published on chain, so the number a
buyer sees can be checked against a ledger the marketplace operator cannot
quietly rewrite. The formula is in `docs/trust-scoring.md`.

**Deployed to Sepolia on 5 November 2026.**

| Contract | Sepolia address | Gas used | Cost at 0.1 gwei |
|---|---|---|---|
| `TrustRegistry` | [`0xeb3812Ea7679e238d61A25C6d4ed4aA74176dbc7`](https://sepolia.etherscan.io/address/0xeb3812Ea7679e238d61A25C6d4ed4aA74176dbc7) | 9,474,198 | 0.00095 ETH |
| `MarketplaceEscrow` | [`0xD62b93B5C0552dB5AFD00ED9dd280BC82804e052`](https://sepolia.etherscan.io/address/0xD62b93B5C0552dB5AFD00ED9dd280BC82804e052) | 12,066,961 | 0.00121 ETH |

Total 0.00215 ETH. The deployer is also the oracle, arbiter and settlement
account; in production those would be separate keys, and
`BACKEND_SIGNER_ADDRESS` exists to separate them.

---

## KPI 2 — Fraud detection accuracy

```
python ml/fraud_detection/train_creditcard.py
```

**Dataset:** Credit Card Fraud Detection (ULB / Worldline, 2013) — 283,726 rows,
473 fraud rows, a fraud rate of 0.167%.

**Protocol:** stratified 80/20 split made *before* any fitting; the scaler and
SMOTE are fitted on the training fold only; the test fold keeps its natural
fraud rate.

| Model | Accuracy | Precision | Recall | F1 | ROC-AUC | PR-AUC |
|---|---|---|---|---|---|---|
| Logistic Regression | 0.9749 | 0.056 | 0.874 | 0.105 | 0.9658 | 0.6851 |
| Random Forest | 0.9993 | 0.794 | 0.811 | 0.802 | 0.9794 | 0.8103 |
| **XGBoost (selected)** | **0.9995** | **0.936** | **0.768** | **0.844** | 0.9746 | **0.8225** |

**The 85% target is met, and meeting it means very little.** Predicting "never
fraud" on this dataset scores **99.83%** accuracy while catching nothing at all.
The model is therefore judged on PR-AUC and on recall at the operating
threshold, and the selection was made on PR-AUC rather than accuracy.

---

## KPI 2b — Order risk (the model the marketplace actually runs)

```
python ml/fraud_detection/train_order_risk.py
```

The live gate is a different model with a different job. It answers: *given what
is known when an order is placed, how likely is it that the order will not
complete?* The label comes from the Olist dataset — whether an order was
actually delivered — and is a fact in the source file.

**This is not a fraud model, and the project does not report it as one.** Olist
publishes no fraud flag; an order can fail because a seller ran out of stock.

| | |
|---|---|
| Orders usable | 97,208 (after excluding orders with fewer than 60 days of observation) |
| Base failure rate | 2.24% |
| Split | temporal, cutoff 18 May 2018 — 77,766 train / 19,442 test |
| Leakage controls | history features built with an expanding window in time order; no post-order column is a feature |

| Model | PR-AUC | ROC-AUC | Recall | Precision |
|---|---|---|---|---|
| Logistic Regression | 0.0287 | **0.6264** | 0.352 | 0.026 |
| **Random Forest (selected)** | **0.0364** | 0.5950 | 0.014 | 0.211 |
| XGBoost | 0.0400 | 0.5763 | 0.198 | 0.026 |

The three models land within a hundredth of each other on PR-AUC, and with 293
failures in the test period that gap is inside the noise. PR-AUC was therefore
bootstrapped over 300 resamples (standard errors ±0.0040, ±0.0071, ±0.0094).
Random Forest and XGBoost came out statistically tied; Logistic Regression did
not reach them. The tie fell to the better ranking behaviour (ROC-AUC) and then
to the simpler model, which selected **Random Forest**. Calibration by isotonic
regression on a held-out slice of the training period moved the Brier score from
**0.0232 to 0.0152**.

Note that the model with the best ROC-AUC (Logistic Regression, 0.6264) is *not*
the one selected. The selection rule ranks on PR-AUC first, which is the right
measure for a 2% positive class, and Logistic Regression is last on it.

**At the operating threshold** (hold above 0.977, warn above 0.045):

| | |
|---|---|
| Share of orders held | 0.01% |
| Of those held, share that really did fail | 100% |
| Base failure rate in the test period | 1.51% |
| Share of all failures caught | 0.3% |

Read that honestly: the hold gate as tuned fires on roughly one order in ten
thousand. Every order it held did fail, but that is a handful of orders, so the
100% carries almost no statistical weight. The warn band is the part that does
useful work. The real finding is that order failure in this dataset is largely
unpredictable from what is knowable at order time — ROC-AUC 0.60 against a
0.50 coin — and the report says so rather than tuning the threshold until the
number flatters the project.

---

## KPI 3 — Recommendation quality

```
python ml/recommendation/evaluate_ranking.py
```

**The +20% CTR target cannot be measured, and no figure is offered for it.** A
click-through rate describes what real people clicked. This deployment has no
users and no click log, so any CTR number would describe a simulation rather
than behaviour. A simulated CTR study that previously reported a +20%
improvement has been deleted from the repository.

What is measured instead is ranking quality on **real purchase histories**.

| | |
|---|---|
| Dataset | UCI Online Retail II (CC BY 4.0) |
| Protocol | temporal hold-out, cutoff 11 September 2011 |
| Training interactions | 392,102 |
| Candidate items | 4,903 |
| Customers evaluated | 1,000 |
| Ground truth | test-period items the customer had never bought before the cutoff |

| Ranker | K | Precision@K | Recall@K | MAP@K | NDCG@K | Hit rate@K |
|---|---|---|---|---|---|---|
| random | 10 | 0.0070 | 0.0021 | 0.0022 | 0.0072 | 0.062 |
| popularity | 10 | 0.0410 | 0.0175 | 0.0177 | 0.0447 | 0.287 |
| **hybrid** | 10 | **0.0661** | **0.0340** | **0.0347** | **0.0755** | **0.395** |

**NDCG@10 is +69.0% relative to the popularity baseline.** Catalogue coverage at
K=10: popularity 1.2%, hybrid 10.6% — the hybrid surfaces roughly nine times as
much of the catalogue.

This is a ranking-quality measurement. It is labelled as one everywhere it
appears, and it does not license any claim about clicks or sales.

---

## KPI 4 — Blockchain transaction time

Measured from real payments made through the application, not from a benchmark
script. Each figure is the server's own round trip: submit, wait for the
receipt, verify it against the contract.

Measured over an end-to-end run that placed an order, funded the escrow,
confirmed delivery, republished a trust score and recorded a dispute.

| | |
|---|---|
**This is the number that counts.** The eight writes below ran against the
contracts deployed on Sepolia, so each one waited for a real block.

| | Sepolia (public) | Ganache (local) |
|---|---|---|
| Network | chain id 11155111 | chain id 1337 |
| Writes measured | 8 | 8 |
| Fastest | 7.73 s (`recordFraudEvent`) | 0.025 s |
| **Mean** | **10.48 s** | 0.047 s |
| Slowest | 14.41 s (`updateTrustScore`) | 0.081 s |
| Threshold | 30 s | 30 s |
| All under threshold | **yes** | yes |

Per operation on Sepolia:

| Operation | Seconds | Gas |
|---|---|---|
| `registerSeller` | 8.01 | 573,961 |
| `recordTransaction` | 9.33 | 157,638 |
| `updateTrustScore` | 14.41 | 44,884 |
| `recordFraudEvent` | 7.73 | 156,355 |
| `escrow.createOrder` | 10.29 | 801,274 |
| `escrow.confirmDelivery` | 11.19 | 60,480 |
| `escrow.raiseDispute` | 11.55 | 143,047 |
| `escrow.resolveDispute` | 11.35 | 59,465 |

The two columns are never averaged. A local chain mines on demand, so its
sub-millisecond figures measure the client library, not a blockchain. The
Sepolia spread of 7.7-14.4 s is roughly one to two block times, which is what
a public network costs. Raw data: `blockchain/build/sepolia-smoke-timings.json`
and `local-smoke-timings.json`.

The earlier prediction in this document was that Sepolia would add "roughly
twelve seconds of block time to every transaction". Measured: a mean of 10.48 s
and a maximum of 14.41 s. Live figures are at `GET /api/analytics/blockchain`.

---

## KPI 5 — Testing

```
cd backend && python -m pytest tests -q          # 134 passing
cd blockchain && npx truffle test                # 69 passing (local EVM)
npm run test:sepolia                             # 8 passing ON SEPOLIA
```

| Suite | Tests | Covers |
|---|---|---|
| `blockchain/test` | 69 | access control, reentrancy, pull payments, replay of order references, dispute outcomes, evidence-hash reuse, timeout release |
| `backend/tests` | 134 | auth and rate limiting, wallet signature binding, catalogue, orders, escrow binding, trust scoring, both models, provenance, settlement/identity separation, recommender A/B |

**"Comprehensive testing on Ethereum testnet" is met.** The 8-test smoke suite
runs against the contracts deployed on Sepolia, using `.deployed()` rather than
building its own instances, so it exercises exactly the bytecode a user would
reach. It covers presence and wiring, seller registration, transaction
recording, trust-score publication, fraud events, replay rejection,
out-of-range rejection, real custody and release of testnet ether, and a
dispute locked and resolved by the arbiter.

The 69 local tests remain the right place for EVM semantics - reentrancy,
pull-payment behaviour, access control, timeout release - because they rebuild
contracts per test, which on a public network would cost more than a faucet
provides and prove nothing extra about the bytecode.

---

## Reduced transaction disputes — a counterfactual, not a measurement

The brief asks the system to "demonstrate ... reduced transaction disputes".
This deployment has no live dispute history, so there is nothing to measure a
reduction against. What can be done honestly is to replay the risk gate over
real orders it never saw in training and count the failures it would have
stopped.

```
python ml/fraud_detection/gate_counterfactual.py
```

Olist test period: **19,442 orders, 293 failures** (1.51% base failure rate).
A "failure" is an order that never reached `delivered` — broader than a dispute.

| Threshold | Orders held | Failures prevented | Good orders blocked | Precision | Lift over base rate |
|---|---|---|---|---|---|
| 0.0449 — **live warn level** | 11 (0.06%) | 2 of 293 | 9 | 0.182 | **12.1×** |
| 0.9689 — **live hold level** | 1 (0.005%) | 1 of 293 | 0 | 1.000 | **66.4×** |

**Read this honestly.** At the thresholds the service actually runs, the gate is
extremely precise and extremely conservative: every order it holds is a real
failure, and it holds almost nothing. It prevents **1 failure in 293** — about
0.3% — not a large share. That is the deliberate consequence of tuning for
precision: the system is built never to block a good order, and it pays for that
with recall.

Four limits on this number, all of which belong in the viva answer:

- It is a historical counterfactual, not a live A/B comparison.
- A blocked order's true outcome is unobservable in production (the selective
  labels problem). This works only because these labels are historical.
- "Failure" is broader than "dispute", so this is an upper bound on disputes.
- The model is trained on a Brazilian marketplace, 2016–2018. Transfer to an
  Indian ONDC context is assumed, not proven.

The full output, including the threshold-0 sanity row, is in
`ml/reports/gate_counterfactual.json`.

---

## What is deliberately not claimed

- No CTR improvement. There are no users to click.
- No *measured* dispute reduction. This deployment has no organic disputes to
  compare against. A historical counterfactual over held-out real orders is
  reported below instead, and is labelled as an estimate, not a measurement.
- Local and public-testnet latency are reported separately and never averaged. Ganache mines instantly; Sepolia does not.
- No ONDC network integration. No production registry or gateway is contacted.

---

## A note on reproducing these numbers

Two of the pipelines carry sampling randomness. Random Forest and XGBoost are
stochastic, so retraining moves PR-AUC by roughly ±0.004 and can change which
model wins the selection tie; the ranking evaluation samples 1,000 customers and
moves NDCG@10 by a similar small margin. Figures in this document are from the
shipped run.

The authoritative numbers for any given build are the ones in
`ml/reports/order_risk_metrics.json` and `ml/reports/ranking_evaluation.json`
after that build's own training run. The interface reads those files directly
rather than any document, so the application always reports what is actually
loaded.
