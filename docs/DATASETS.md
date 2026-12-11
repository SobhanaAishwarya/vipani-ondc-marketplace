# Datasets

Every dataset this project uses, why it was chosen, what it is used for, and
what it cannot support. The live version of this record — with the SHA-256 of
each file as actually downloaded and the row counts as actually loaded — is
served at `GET /api/data-sources` and rendered at `/data-sources.html`.

---

## The rule this project works to

No component is fed data that this project generated for itself. Where a
pipeline cannot reach its source it fails loudly rather than substituting
anything, and that behaviour is enforced by a test
(`test_ingestion_never_substitutes_generated_data`).

Two things that were generated have been removed rather than relabelled:

| Removed | What it was |
|---|---|
| `ml/fraud_detection/generate_marketplace_dataset.py` and `train_marketplace.py` | 60,000 invented transactions with a hand-written fraud rule, and the model trained on them. A model trained that way learns the rule it was handed |
| `ml/recommendation/evaluate_ctr.py` and its report | a simulated user population producing a click-through rate. No real person clicked anything, so the figure measured nothing |

---

## 1. UCI Online Retail II

| | |
|---|---|
| Publisher | UCI Machine Learning Repository; donated by Dr Daqing Chen, London South Bank University |
| Citation | Chen, D. (2012). *Online Retail II* [Dataset]. UCI ML Repository. https://doi.org/10.24432/C5CG6D |
| Licence | **CC BY 4.0** |
| Size | 1,067,371 rows |
| File read | `data/raw/online_retail_II.csv` (checksummed at ingestion) |

**Why this dataset.** It is one of very few openly licensed retail datasets that
carries real transaction-level detail: an invoice, a customer, a product code, a
quantity, a unit price and a timestamp. That shape is what both a catalogue and
a recommendation evaluation need, and the CC BY licence permits use without
restriction.

**Columns used.** `Invoice`, `StockCode`, `Description`, `Quantity`,
`InvoiceDate`, `Price`, `Customer ID`.

**What it feeds.**

| Component | How |
|---|---|
| Catalogue | 4,903 distinct products, one per stock code. Name is the most frequent description in the source; price is the mean unit price; "stock" is units sold over the period, which is a real observation and is labelled as such in the interface |
| Network participant | The retailer is modelled as one seller, named for what it is |
| Recommendation evaluation | 392,102 real user–item interactions, split temporally |

**Cleaning.** Cancellation invoices (prefix `C`) dropped — 19,494 rows.
Non-positive quantity or price dropped. Administrative stock codes with no
leading digit dropped (`POST`, `DOT`, `BANK CHARGES`, …). For the interaction
log, rows with no customer id dropped — 242,257 of them, about 22%, because an
interaction that cannot be attributed to a buyer is not an interaction.

**Mapping to the ONDC use case.** A single seller's catalogue and its real
repeat-purchase behaviour stand in for one network participant and its
customers. It models discovery and ranking; it cannot model a multi-seller
network on its own, which is why the second dataset exists.

**Limitations, stated up front.** One UK online gift retailer, 2009–2011. No
ratings, no images, no seller identities. Customer ids are anonymous integers.

---

## 2. Olist Brazilian E-Commerce

| | |
|---|---|
| Publisher | Olist Store, published on Kaggle as `olistbr/brazilian-ecommerce` |
| Citation | Olist and André Sionek (2018). *Brazilian E-Commerce Public Dataset by Olist*. Kaggle |
| Licence | **CC BY-NC-SA 4.0** (non-commercial) |
| Files read | orders (99,441 rows), order items (112,650), products (32,951), sellers (3,095), customers (99,441), reviews (100,000), category translation (71) |

**Why this dataset.** It is a genuinely multi-seller marketplace with per-order
outcomes: status, promised delivery date, actual delivery date, and a review
score. That is exactly what a trust score and an order-risk model need, and
nothing in the Online Retail data can supply it.

**Columns used.** `order_id`, `customer_id`, `order_status`,
`order_purchase_timestamp`, `order_delivered_customer_date`,
`order_estimated_delivery_date`, `seller_id`, `product_id`, `price`,
`product_category_name`, `customer_unique_id`, `review_score`.

**What it feeds.**

| Component | How |
|---|---|
| Network participants | 60 sellers, ranked by real order-item count |
| Catalogue | 709 items with real category, price and physical attributes |
| Trust scores | 36,406 orders and 36,642 reviews attributed to those sellers — delivered, cancelled, late, average review |
| Order-risk model | 97,208 orders with a real delivered/not-delivered label |

**Two decisions worth stating.**

*Olist orders are not loaded as this marketplace's orders.* They were placed by
Olist's customers on Olist's marketplace. Writing them into the `orders` table
would make this application's dashboards report other people's commerce as its
own. They live in a separate `seller_performance` table and are labelled as
observed behaviour wherever they appear.

*Low reviews are not disputes.* Olist has no dispute or refund-claim field. A
1–2 star review is stored as `low_review_count` and named for what it is. It is
not counted in the dispute term of the trust formula, because it is not a
dispute.

**Mapping to the ONDC use case.** Many independent sellers with differing
delivery performance is the situation a network-level trust mechanism exists to
address, and it is the closest openly licensed analogue to an ONDC seller
population that could be found.

**Limitations.** Seller and product identifiers are anonymised hashes. Product
titles are not published, so a catalogue item's name is built from its real
category and its real product id — derived, not invented. Brazilian marketplace,
2016–2018. Non-commercial licence, which constrains how this project may be
used.

---

## 3. Credit Card Fraud Detection

| | |
|---|---|
| Publisher | Université Libre de Bruxelles / Worldline, 2013 |
| Licence | **ODbL 1.0** |
| Size | 283,726 rows, 473 fraud, 0.167% |

**Why this dataset.** It is the only openly licensed dataset available to this
project that carries a **real fraud label** applied by the institution that
observed the transactions. Everything else considered either had no fraud
column or no declared licence.

**Columns used.** `V1`–`V28` (PCA components), `Amount`, `Time`, `Class`.

**What it feeds.** The fraud-detection result reported for KPI 2.

**Mapping to the ONDC use case.** It is an experimental proxy, and is described
as one. Payment fraud on a card network is not marketplace fraud on an open
commerce network; what transfers is the method — handling extreme class
imbalance, choosing on PR-AUC rather than accuracy, calibrating probabilities —
not the model itself.

**Limitations.** Features are PCA components with no published meaning, so the
model cannot be interrogated for *why*. Two days of European card transactions
from 2013.

---

## Considered and rejected

| Dataset | Why not |
|---|---|
| Amazon Reviews 2023 | No declared licence. Excluded on those grounds alone |
| Any scraped retail catalogue | The brief rules out scraping, and so does this project |
| ONDC production transaction data | Does not exist publicly. Joining the network needs credentials, a whitelisted domain and certification that an academic project cannot obtain |

---

## What no dataset could supply

These gaps are declared in the interface rather than filled in:

| Gap | Why it is empty |
|---|---|
| Product ratings | Neither source publishes per-product ratings. Listings show "no ratings recorded" |
| Product images | Neither source ships images. Each listing gets artwork generated from its own name, which never pretends to be a photograph |
| Seller verification | Nothing in either dataset verifies a business identity, so every imported seller is unverified and loses the 15-point verification component |
| Orders, disputes and blockchain records | Created only by real use of the application. Zero on a fresh install |
| Live click-through data | Requires real users |

---

## Reproducing the ingestion

```bash
python backend/scripts/seed.py --reset
```

Each file is downloaded (or reused from cache), checksummed, schema-validated
against the columns the pipeline was written for, cleaned, and loaded with
provenance on every row. The run writes a JSON manifest per dataset to
`data/metadata/` and an audit row to the `data_sources` table.
