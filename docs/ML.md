# Machine learning

Three learned components, each with its own dataset, its own job and its own
honest limits. The numbers here are reproduced by the commands shown; the full
metric files live in `ml/reports/`.

---

## Contents

1. [Fraud detection](#1-fraud-detection) — real labelled fraud
2. [Order risk](#2-order-risk) — the model the marketplace actually runs
3. [Recommendation](#3-recommendation) — hybrid ranking, evaluated offline
4. [Why the two risk models are separate](#4-why-the-two-risk-models-are-separate)
5. [What was removed and why](#5-what-was-removed-and-why)

---

## 1. Fraud detection

```bash
python ml/fraud_detection/train_creditcard.py
```

**Data.** Credit Card Fraud Detection (ULB / Worldline, 2013). 283,726 rows,
473 fraud, 0.167%. ODbL 1.0.

**Pipeline.** Load → clean → EDA → feature engineering (33 predictors from the
28 PCA components plus amount and time derivatives) → stratified split *before*
any fitting → imbalance handling → train → evaluate → persist.

**Imbalance handling.** `class_weight="balanced"` for logistic regression, SMOTE
*inside* the pipeline for random forest so it only ever sees the training fold,
and `scale_pos_weight` computed from the training fold for XGBoost. The test
fold keeps its natural 0.167% fraud rate throughout.

**Results.**

| Model | Accuracy | Precision | Recall | F1 | ROC-AUC | PR-AUC |
|---|---|---|---|---|---|---|
| Logistic Regression | 0.9749 | 0.056 | 0.874 | 0.105 | 0.9658 | 0.6851 |
| Random Forest | 0.9993 | 0.794 | 0.811 | 0.802 | 0.9794 | 0.8103 |
| **XGBoost (selected)** | **0.9995** | **0.936** | **0.768** | **0.844** | 0.9746 | **0.8225** |

Confusion matrix for the selected model on 56,746 test rows: 56,646 true
negative, 5 false positive, 22 false negative, 73 true positive.

**Why accuracy is not the headline.** Predicting "never fraud" scores **99.83%**
on this test fold and catches nothing. The selection was made on PR-AUC, which
is the metric that notices the positive class at this imbalance. Logistic
regression has the best recall (0.874) but flags 1,410 legitimate transactions
to get it; XGBoost trades 10 points of recall for a twentyfold improvement in
precision, which is the trade a payment system actually wants.

**What this model is not.** It is trained on card transactions, not on
marketplace orders. It is reported as the project's fraud-detection result and
is not the model that screens live orders.

---

## 2. Order risk

```bash
python ml/fraud_detection/train_order_risk.py
```

This is the model the running marketplace uses, at `POST /api/fraud/predict`
and in the order gate.

**The question it answers.** Given what is known at the moment an order is
placed, how likely is it that the order will not complete?

**Data.** Olist Brazilian E-Commerce. The label is whether an order's final
status is `delivered` — a fact recorded in the source file, not a judgement this
project made.

**Two things that keep the label honest.**

*Right censoring.* An order placed three days before the file ends may be
"shipped" simply because it has not arrived yet. Only orders with at least 60
days of observation are used, so every order in the sample had time to complete.

*Orders with no line items are dropped, and that removes a real failure mode.*
603 of the 609 `unavailable` orders have no rows in the order-items file at all
— no price, no product, no seller — so none of the features exist for them. They
are excluded and the count is reported, rather than quietly absorbed.

**Feature contract.** Fifteen features, deliberately few, because every one has
to be computable in **both** worlds: from the Olist file at order time, and from
this marketplace at order time. A feature available in only one would train fine
and then be a constant at serving time, silently shifting the input
distribution.

```
order_value, log_order_value, item_count, avg_item_price,
hour_of_day, day_of_week, is_night, is_weekend,
seller_prior_orders, seller_prior_failure_rate, seller_is_new,
category_prior_failure_rate, price_vs_category_mean,
buyer_prior_orders, buyer_is_new
```

Nothing knowable only *after* the order — a delivery date, a review, the final
status — is a feature.

**Leakage control.** A seller's failure rate computed over the whole file would
include the order being predicted. Instead the orders are walked in time order
and every history feature uses only what had already happened. The first order a
seller ever takes sees a seller history of zero, exactly as it would in
production. The split is temporal, not random.

**Results** (77,766 train / 19,442 test, 2.24% base failure rate):

| Model | PR-AUC | ROC-AUC | Recall | Precision |
|---|---|---|---|---|
| Logistic Regression | 0.0287 | **0.6264** | 0.352 | 0.026 |
| **Random Forest (selected)** | **0.0364** | 0.5950 | 0.014 | 0.211 |
| XGBoost | 0.0400 | 0.5763 | 0.198 | 0.026 |

**Model selection.** The three land within a hundredth of each other on PR-AUC,
and with 293 failures in the test period that gap is well inside the noise.
Picking the top of a noisy ranking is how a project ends up reporting a model
that only won its sample. So PR-AUC is bootstrapped over 300 resamples
(standard errors ±0.0040, ±0.0071, ±0.0094), every model within one standard
error of the best is treated as tied — Random Forest and XGBoost were, Logistic
Regression was not — and the choice falls to the better ranking behaviour and
then to the simpler model. That selects **Random Forest**.

Worth stating plainly, because it looks wrong at a glance: the model with the
best ROC-AUC is not the one chosen. The rule ranks on PR-AUC first, which is the
appropriate measure when 2% of rows are positive, and Logistic Regression comes
last on it.

**Calibration.** Isotonic regression fitted on the last 15% of the training
period. Brier score **0.0232 → 0.0152**, so an "8%" from this model means
roughly eight in a hundred.

**Operating point.** Thresholds come from quantiles of the training period, with
a floor at a multiple of the base rate so the bands always mean something:

| | |
|---|---|
| Hold above | 0.977 (99th percentile, at least 5× the base rate) |
| Warn above | 0.045 (90th percentile, at least 2× the base rate) |
| Orders held | 0.01% |
| Of those, share that really failed | 100% — but that is a handful of orders, so it carries little statistical weight |
| Share of all failures caught | 0.3% |

The calibrated scores are heavily concentrated near zero, so the 99th percentile
of the training distribution lands at 0.977 and the hold band almost never
fires. The warn band, at 0.045, is the one doing useful work.

**Serving-time clipping.** A tree model asked about an order ten times larger
than anything in its training data does not extrapolate; it answers from
whichever leaf is nearest, which can be a *lower* risk than an ordinary order.
That is a hole a large order could be driven through. Each feature is therefore
clipped to the 1st–99th percentile range seen in training before scoring, which
turns the answer into "at least as extreme as the largest case I was trained
on".

**Honest assessment.** ROC-AUC 0.60 is weak — better than a coin, well short of
useful on its own. Order failure in this dataset is largely unpredictable from
what is knowable at order time, and that is the finding. The hold gate as tuned
is extremely conservative and catches 0.3% of failures; it is a safety valve,
not a fraud filter. Nothing here was tuned until the number looked good.

**Run-to-run variation.** Random Forest and XGBoost carry sampling randomness,
so retraining moves PR-AUC by roughly ±0.004 and can change which of the two
wins the tie. The figures above are from the shipped run; the authoritative
numbers for any given build are whatever `ml/reports/order_risk_metrics.json`
holds after training, and the interface reads its model name from that file
rather than from this document.

**Limitations.** Trained on a Brazilian marketplace, 2016–2018; applying it here
transfers that marketplace's failure patterns. Only features present in both
worlds are used, so signals a real platform would have (device, payment
instrument, address history) are absent.

---

## 3. Recommendation

```bash
python ml/recommendation/evaluate_ranking.py
```

**The engine** (`ml/recommendation/engine.py`) is a hybrid of three signals,
blended by how much history the buyer has:

| Arm | What it is |
|---|---|
| Content | TF-IDF over name, category (weighted ×3), description, price band and rating band; the buyer's taste profile is the interaction-weighted mean of the items they engaged with |
| Collaborative | item–item cosine similarity over a column-normalised buyer×item matrix, built only when there is enough co-engagement to learn from |
| Popularity | Bayesian-damped engagement plus rating, so a sparsely-rated item is pulled toward the prior instead of topping the list on one review |

The blend shifts with history length: a buyer with nothing gets popularity, and
weight moves to content and collaborative as history accumulates. The result is
then re-ranked by a documented matching score that folds in seller trust and
subtracts a fraud penalty — which is how the blockchain trust score becomes a
ranking feature rather than a decoration.

**Evaluation.** Ranking quality on real purchase histories from Online Retail
II, with a temporal hold-out: models fit on the first 80% of the timeline, and
the ground truth is the test-period items a customer had never bought before the
cutoff. Items already purchased are excluded from the ranking, so the task is to
find something new.

| Ranker | K | Precision@K | Recall@K | MAP@K | NDCG@K | Hit rate@K |
|---|---|---|---|---|---|---|
| random | 5 | 0.0072 | 0.0012 | 0.0034 | 0.0073 | 0.035 |
| random | 10 | 0.0070 | 0.0021 | 0.0022 | 0.0072 | 0.062 |
| random | 20 | 0.0066 | 0.0036 | 0.0016 | 0.0072 | 0.105 |
| popularity | 5 | 0.0494 | 0.0122 | 0.0260 | 0.0493 | 0.194 |
| popularity | 10 | 0.0410 | 0.0175 | 0.0177 | 0.0447 | 0.287 |
| popularity | 20 | 0.0348 | 0.0282 | 0.0129 | 0.0429 | 0.401 |
| **hybrid** | 5 | 0.0750 | 0.0203 | 0.0460 | 0.0789 | 0.269 |
| **hybrid** | 10 | **0.0661** | **0.0340** | **0.0347** | **0.0755** | **0.395** |
| **hybrid** | 20 | 0.0559 | 0.0544 | 0.0271 | 0.0736 | 0.521 |

**NDCG@10 +69.0% over popularity.** Catalogue coverage at K=10: random 87.9%,
popularity 1.2%, hybrid 10.6%.

**What this cannot show.** It is not a click-through rate, not an A/B test, and
not evidence that sales would rise. The log records purchases only — there are
no views and no negative feedback, so an item that was never bought is treated
as irrelevant when it may simply never have been seen. Every candidate item
belongs to one seller and one category, so the matching-score re-ranking is
exercised here but not meaningfully evaluated. Customers with fewer than five
training items are excluded, so these figures describe returning customers and
say nothing about cold start.

---

## 4. Why the two risk models are separate

| | Fraud detection | Order risk |
|---|---|---|
| Question | was this transaction fraudulent? | will this order complete? |
| Label | a real fraud flag from the issuer | whether the order was delivered |
| Data | card transactions | marketplace orders |
| Role | the project's reported fraud result | the live gate on every order |

Collapsing them into one "fraud model" would mean either claiming the
marketplace detects fraud it has no labels for, or reporting a card-fraud number
as though it described marketplace orders. Both would be false, so they stay
separate and are reported separately.

---

## 5. What was removed and why

**`generate_marketplace_dataset.py` and `train_marketplace.py`.** They produced
60,000 transactions and labelled them fraudulent with a hand-written rule, then
trained a model on the result. A model trained that way learns the rule it was
handed; its accuracy describes the generator. Both files and their metrics are
deleted.

**`evaluate_ctr.py`.** It built a simulated user population and computed a
click-through rate from it, reporting a +20% improvement. No real person clicked
anything, so the number measured nothing. The file, its report, and every claim
that cited it are gone, replaced by the offline ranking evaluation above.
