# Recommendation engine and buyer–seller matching

## Design

`ml/recommendation/engine.py` is pure Python/NumPy/scikit-learn with **no database
dependency**, so it can be unit-tested and evaluated offline. The database wrapper lives
separately in `backend/app/services/recommendation_service.py`.

### Interaction weights

| Interaction | Weight | Why |
|---|---|---|
| `PURCHASE` | 5.0 | strongest possible statement of taste |
| `CART` | 3.0 | serious intent |
| `CLICK` | 2.0 | deliberate |
| `SEARCH` | 1.5 | intent, but not product-specific |
| `VIEW` | 1.0 | weakest |

### 1. Content-based (TF-IDF + cosine similarity)

Each product becomes a document: `name + category ×3 + description + price band + rating
band`. The category is repeated because it is the strongest taste signal available. TF-IDF
with bigrams, 6,000 features max.

A buyer's taste profile is the weighted mean of the vectors of the products they engaged
with; candidates are ranked by cosine similarity to it.

**Strength:** works from the very first interaction, and handles brand-new products that no
one has bought yet. **Weakness:** can only recommend things that *look* like what you have
already seen.

### 2. Item–item collaborative filtering

Build a buyer × product matrix of weighted interactions, normalise the columns (so popular
items do not dominate every similarity), compute item–item cosine similarity, zero the
diagonal.

**Strength:** finds patterns no text reveals — yoga mats and protein powder have nothing in
common textually but are bought by the same people. **Weakness:** needs co-engagement data.

The engine therefore **checks before using it**: collaborative filtering is enabled only
when there are ≥ 3 interactions per buyer on average and ≥ 50 non-zero matrix cells.
Below that the similarities are noise, and the engine says so — the API returns
`hybrid(content+popularity)` rather than pretending CF contributed.

### 3. Popularity fallback (Bayesian-damped)

```
damped_rating = (rating × rating_count + 3.5 × 12) / (rating_count + 12)
popularity    = 0.6 × normalised_log_engagement + 0.4 × (damped_rating / 5)
```

The damping is the important bit: a product with 2 ratings at 5.0 must not outrank one with
300 at 4.6. Pulling sparse ratings toward a prior of 3.5 fixes that.

### The adaptive blend

| Buyer history | Content | Collaborative | Popularity |
|---|---|---|---|
| none | 0.00 | 0.00 | **1.00** |
| 1–2 interactions | 0.45 | 0.20 | 0.35 |
| 3–9 | 0.45 | 0.40 | 0.15 |
| 10+ | 0.40 | 0.50 | 0.10 |
| *(CF unusable)* | 0.55–0.80 | 0.00 | 0.20–0.45 |

## Buyer–seller matching (assignment Section 16)

Relevance alone is not enough: a perfectly relevant product from a seller with a 20/100
trust score is a bad recommendation. The matching score re-ranks:

```
Matching = 0.45 × relevance
         + 0.22 × trust          (seller_trust / 100)
         + 0.13 × rating         (rating / 5)
         + 0.10 × price_fit
         + 0.05 × availability
         − 0.15 × fraud_risk     (1 − 0.65^fraud_flags)
```

**Price fit** is a log-normal kernel around the buyer's average spend:
`exp(−(ln(price/buyer_avg))² / 1.2)`. It peaks at the buyer's usual price level and decays
symmetrically in log space, so half-price and double-price are penalised equally — which is
right, because a buyer who spends ₹2,000 is as unlikely to want a ₹200 item as a ₹20,000 one.

**Availability** is 1.0 above 10 units, 0.6 for 1–10, 0 for out of stock (which is excluded
outright).

This is the step that ties the recommender to the trust and fraud systems, and it is what
the assignment means by intelligent buyer–seller matching.

## Explanations

Every recommendation carries a human-readable reason, derived from whichever component
dominated:

- "Recommended because you frequently viewed Electronics" (content)
- "Buyers with browsing patterns like yours also engaged with this" (collaborative)
- "Highly-rated Fashion from a seller with an 88/100 trust score" (trust-driven)
- "Popular on the marketplace right now — shown while we learn your taste" (cold start)

A recommendation nobody can explain is a recommendation nobody trusts, and it is also
impossible to debug.

## Measurement

**There is no click-through-rate result, and that is deliberate.** A CTR describes what
real people clicked. This deployment has no users and no click log, so any CTR figure would
describe a simulation rather than behaviour. A simulated study that previously reported a
+57% improvement has been deleted from the repository along with its report.

Impressions and clicks *are* logged to `recommendation_events` when a slate is served, with
a click attributed to the most recent matching impression rather than to a free-floating
row — so the figure becomes real the moment the application has real users. Until then it
reads zero, and the admin page says why.

What is measured instead is **ranking quality on real purchase histories**:
`ml/recommendation/evaluate_ranking.py` fits on the first 80% of the UCI Online Retail II
timeline and asks each ranker to recover items a customer went on to buy and had never
bought before. NDCG@10 is **0.0743 for the hybrid engine against 0.0447 for popularity**,
a relative improvement of **66.4%**, over 1,000 customers and 4,903 candidate items.

That is a different claim from a CTR, and it is labelled as one everywhere it appears.
Protocol, full metric table and limitations: [`ML.md`](ML.md) and
[`kpi-results.md`](kpi-results.md).

## Performance

TF-IDF over the whole catalog plus item–item similarity is too expensive per request, so the
fitted engine is cached for 120 seconds and invalidated whenever the catalog or interaction
count changes.

## Limitations

- No matrix factorisation (SVD/ALS) or neural embeddings — item–item CF is the simplest
  thing that works at this data scale.
- No session-based or sequential modelling.
- No exploration: the ranking is purely greedy, so it will under-explore the long tail. A
  production system would add an epsilon-greedy or bandit layer.
- Cold-start products rely entirely on their text description.
