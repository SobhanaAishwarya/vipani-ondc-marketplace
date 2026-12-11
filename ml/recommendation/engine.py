"""Hybrid recommendation + buyer-seller matching engine.

Three strategies, combined:

  1. CONTENT-BASED
     Each product is turned into a TF-IDF vector over
     "name + category + description + price band + rating band".
     A buyer's taste profile is the weighted mean of the vectors of the
     products they interacted with (purchase 5.0 > cart 3.0 > click 2.0 >
     view 1.0). Candidate products are ranked by cosine similarity to that
     profile. This works from the buyer's very first interaction.

  2. ITEM-ITEM COLLABORATIVE FILTERING
     Build a buyer x product interaction matrix, then item-item cosine
     similarity. Products co-engaged by the same buyers score highly for a
     buyer who engaged with one of them. This captures taste patterns that no
     text description exposes, but needs enough overlapping interaction data
     to be meaningful - so it is only used when the matrix is dense enough.

  3. POPULARITY FALLBACK
     Bayesian-damped popularity: a product with 2 interactions and a 5-star
     rating must not outrank one with 300 interactions and 4.6 stars.
     Used for cold-start buyers and to backfill short candidate lists.

  HYBRID SCORE = w_content * content + w_collab * collaborative + w_pop * popularity
  Weights adapt: a buyer with no history gets pure popularity; a buyer with
  rich history shifts weight onto content and collaborative signals.

  Finally, MATCHING (assignment Section 16) re-ranks by multiplying the
  relevance score with marketplace-quality signals - seller trust, rating,
  price suitability, availability - and subtracting the seller's fraud risk.

This module is pure Python/NumPy/scikit-learn and has NO database dependency,
so it can be unit-tested and evaluated offline.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field

import numpy as np
from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.metrics.pairwise import cosine_similarity

# Interaction weights: a purchase says far more about taste than a view.
INTERACTION_WEIGHTS: dict[str, float] = {
    "VIEW": 1.0,
    "CLICK": 2.0,
    "SEARCH": 1.5,
    "CART": 3.0,
    "PURCHASE": 5.0,
}

# Matching-score weights (Section 16 of the assignment).
MATCH_WEIGHTS = {
    "relevance": 0.45,
    "trust": 0.22,
    "rating": 0.13,
    "price": 0.10,
    "availability": 0.05,
    "fraud_penalty": 0.15,  # subtracted
}

PRIOR_RATING = 3.5      # Bayesian prior for the popularity damping
PRIOR_STRENGTH = 12.0


@dataclass
class ProductRecord:
    id: int
    name: str
    category: str
    description: str
    price: float
    currency: str = "INR"
    rating: float = 0.0
    rating_count: int = 0
    stock: int = 0
    seller_id: int = 0
    seller_name: str = ""
    seller_trust: float = 50.0
    seller_fraud_flags: int = 0
    image_url: str | None = None


@dataclass
class Interaction:
    buyer_id: int
    product_id: int
    interaction_type: str


@dataclass
class Scored:
    product: ProductRecord
    recommendation_score: float
    matching_score: float
    reason: str
    components: dict[str, float] = field(default_factory=dict)


def _price_band(price: float) -> str:
    if price < 500:
        return "priceband_budget"
    if price < 2000:
        return "priceband_value"
    if price < 10000:
        return "priceband_midrange"
    if price < 50000:
        return "priceband_premium"
    return "priceband_luxury"


def _rating_band(rating: float) -> str:
    if rating >= 4.5:
        return "ratingband_excellent"
    if rating >= 4.0:
        return "ratingband_good"
    if rating >= 3.0:
        return "ratingband_average"
    return "ratingband_low"


class RecommendationEngine:
    """Fit once over the catalog + interaction log, then serve many buyers."""

    def __init__(self, products: list[ProductRecord], interactions: list[Interaction]):
        self.products = [p for p in products if p.stock > 0]
        self.interactions = interactions
        self.index_by_id = {p.id: i for i, p in enumerate(self.products)}
        self.id_by_index = {i: p.id for i, p in enumerate(self.products)}

        # A buyer's history is looked up on every request, and offline
        # evaluation looks up thousands of buyers against a log with hundreds of
        # thousands of rows. Indexing once keeps that a dictionary lookup
        # instead of a full scan per buyer; the contents are unchanged.
        self.history_by_buyer: dict[int, list[Interaction]] = {}
        for interaction in interactions:
            self.history_by_buyer.setdefault(interaction.buyer_id, []).append(interaction)

        self._fit_content()
        self._fit_collaborative()
        self._fit_popularity()

    # ------------------------------------------------------------- content
    def _document(self, p: ProductRecord) -> str:
        # The category is repeated so it carries more weight than a single
        # description term - category is the strongest taste signal we have.
        return " ".join(
            [
                p.name,
                p.category,
                p.category,
                p.category,
                p.description or "",
                _price_band(p.price),
                _rating_band(p.rating),
            ]
        )

    def _fit_content(self) -> None:
        if not self.products:
            self.tfidf = None
            self.item_vectors = None
            return
        self.tfidf = TfidfVectorizer(
            stop_words="english", max_features=6000, ngram_range=(1, 2), min_df=1
        )
        self.item_vectors = self.tfidf.fit_transform([self._document(p) for p in self.products])

    # ------------------------------------------------- collaborative filtering
    def _fit_collaborative(self) -> None:
        n_items = len(self.products)
        if n_items == 0 or not self.interactions:
            self.item_similarity = None
            self.buyer_rows = {}
            self.cf_density = 0.0
            return

        buyers = sorted({i.buyer_id for i in self.interactions})
        self.buyer_rows = {b: r for r, b in enumerate(buyers)}
        matrix = np.zeros((len(buyers), n_items), dtype=np.float32)

        for it in self.interactions:
            col = self.index_by_id.get(it.product_id)
            if col is None:
                continue
            matrix[self.buyer_rows[it.buyer_id], col] += INTERACTION_WEIGHTS.get(
                it.interaction_type, 1.0
            )

        self.interaction_matrix = matrix
        nonzero = int((matrix > 0).sum())
        self.cf_density = nonzero / max(1, matrix.size)

        # Collaborative filtering needs co-engagement to be meaningful. With too
        # few interactions per buyer the item-item similarities are noise, so we
        # only build the matrix when there is something to learn from.
        interactions_per_buyer = len(self.interactions) / max(1, len(buyers))
        self.cf_usable = interactions_per_buyer >= 3 and nonzero >= 50

        if self.cf_usable:
            # normalise columns so popular items do not dominate every similarity
            norms = np.linalg.norm(matrix, axis=0, keepdims=True)
            norms[norms == 0] = 1.0
            self.item_similarity = cosine_similarity((matrix / norms).T)
            np.fill_diagonal(self.item_similarity, 0.0)
        else:
            self.item_similarity = None

    # ---------------------------------------------------------- popularity
    def _fit_popularity(self) -> None:
        # An empty catalog is a real state: a brand-new marketplace, or one
        # where every product happens to be out of stock. NumPy reductions over
        # a zero-length array raise, so return early rather than crash the
        # recommendations endpoint.
        if not self.products:
            self.popularity = np.zeros(0, dtype=np.float32)
            return

        counts = np.zeros(len(self.products), dtype=np.float32)
        for it in self.interactions:
            idx = self.index_by_id.get(it.product_id)
            if idx is not None:
                counts[idx] += INTERACTION_WEIGHTS.get(it.interaction_type, 1.0)

        # Bayesian-damped rating: pulls sparsely-rated products toward the prior.
        damped = np.array(
            [
                (p.rating * p.rating_count + PRIOR_RATING * PRIOR_STRENGTH)
                / (p.rating_count + PRIOR_STRENGTH)
                for p in self.products
            ],
            dtype=np.float32,
        )
        engagement = np.log1p(counts)
        if engagement.max() > 0:
            engagement = engagement / engagement.max()
        self.popularity = 0.6 * engagement + 0.4 * (damped / 5.0)

    # -------------------------------------------------------------- scoring
    def _buyer_history(self, buyer_id: int) -> list[Interaction]:
        return self.history_by_buyer.get(buyer_id, [])

    def _content_scores(self, history: list[Interaction]) -> np.ndarray:
        n = len(self.products)
        if self.item_vectors is None or not history:
            return np.zeros(n, dtype=np.float32)

        rows, weights = [], []
        for it in history:
            idx = self.index_by_id.get(it.product_id)
            if idx is None:
                continue
            rows.append(idx)
            weights.append(INTERACTION_WEIGHTS.get(it.interaction_type, 1.0))
        if not rows:
            return np.zeros(n, dtype=np.float32)

        w = np.asarray(weights, dtype=np.float32).reshape(-1, 1)
        profile = np.asarray((self.item_vectors[rows].multiply(w)).sum(axis=0)) / w.sum()
        scores = cosine_similarity(profile, self.item_vectors).ravel()
        return np.clip(scores, 0.0, 1.0).astype(np.float32)

    def _collaborative_scores(self, history: list[Interaction]) -> np.ndarray:
        n = len(self.products)
        if self.item_similarity is None or not history:
            return np.zeros(n, dtype=np.float32)

        scores = np.zeros(n, dtype=np.float32)
        for it in history:
            idx = self.index_by_id.get(it.product_id)
            if idx is None:
                continue
            scores += self.item_similarity[idx] * INTERACTION_WEIGHTS.get(
                it.interaction_type, 1.0
            )
        if scores.max() > 0:
            scores = scores / scores.max()
        return scores

    def _blend_weights(self, history_len: int) -> dict[str, float]:
        """Adapt the mix to how much evidence we have about this buyer."""
        if history_len == 0:
            return {"content": 0.0, "collaborative": 0.0, "popularity": 1.0}
        if not getattr(self, "cf_usable", False):
            # not enough co-engagement data for CF to mean anything
            if history_len < 3:
                return {"content": 0.55, "collaborative": 0.0, "popularity": 0.45}
            return {"content": 0.80, "collaborative": 0.0, "popularity": 0.20}
        if history_len < 3:
            return {"content": 0.45, "collaborative": 0.20, "popularity": 0.35}
        if history_len < 10:
            return {"content": 0.45, "collaborative": 0.40, "popularity": 0.15}
        return {"content": 0.40, "collaborative": 0.50, "popularity": 0.10}

    # ------------------------------------------------------------- matching
    @staticmethod
    def _price_suitability(price: float, buyer_avg_price: float | None) -> float:
        """1.0 when the price sits at the buyer's usual level, decaying away."""
        if not buyer_avg_price or buyer_avg_price <= 0:
            return 0.5
        ratio = price / buyer_avg_price
        # a half-to-double band is comfortable; beyond that suitability falls off
        return float(math.exp(-((math.log(max(ratio, 1e-6))) ** 2) / 1.2))

    def matching_score(
        self, product: ProductRecord, relevance: float, buyer_avg_price: float | None
    ) -> tuple[float, dict[str, float]]:
        """Buyer-seller matching score (assignment Section 16).

            Matching = w_r*relevance + w_t*trust + w_ra*rating
                     + w_p*price_fit + w_a*availability - w_f*fraud_risk
        """
        trust = max(0.0, min(1.0, product.seller_trust / 100.0))
        rating = max(0.0, min(1.0, product.rating / 5.0))
        price_fit = self._price_suitability(product.price, buyer_avg_price)
        availability = 1.0 if product.stock > 10 else (0.6 if product.stock > 0 else 0.0)
        # Each confirmed fraud flag against the seller removes credibility.
        fraud_risk = 1.0 - (0.65**max(0, product.seller_fraud_flags))

        w = MATCH_WEIGHTS
        score = (
            w["relevance"] * relevance
            + w["trust"] * trust
            + w["rating"] * rating
            + w["price"] * price_fit
            + w["availability"] * availability
            - w["fraud_penalty"] * fraud_risk
        )
        components = {
            "relevance": round(relevance, 4),
            "trust": round(trust, 4),
            "rating": round(rating, 4),
            "price_fit": round(price_fit, 4),
            "availability": round(availability, 4),
            "fraud_risk": round(fraud_risk, 4),
        }
        return max(0.0, min(1.0, score)), components

    # ------------------------------------------------------------ reasoning
    def _reason(
        self,
        product: ProductRecord,
        parts: dict[str, float],
        weights: dict[str, float],
        top_categories: list[str],
    ) -> str:
        if weights["popularity"] >= 0.9:
            return "Popular on the marketplace right now - shown while we learn your taste"

        driver = max(
            ("content", parts["content"] * weights["content"]),
            ("collaborative", parts["collaborative"] * weights["collaborative"]),
            ("popularity", parts["popularity"] * weights["popularity"]),
            key=lambda kv: kv[1],
        )[0]

        if driver == "content" and top_categories:
            return f"Recommended because you frequently viewed {top_categories[0]}"
        if driver == "content":
            return f"Matches the {product.category} items you have been browsing"
        if driver == "collaborative":
            return "Buyers with browsing patterns like yours also engaged with this"
        if product.seller_trust >= 80:
            return f"Highly-rated {product.category} from a seller with a {product.seller_trust:.0f}/100 trust score"
        return f"Trending in {product.category}"

    # -------------------------------------------------------------- public
    def recommend(
        self, buyer_id: int, top_n: int = 10, exclude_purchased: bool = True
    ) -> list[Scored]:
        if not self.products:
            return []

        history = self._buyer_history(buyer_id)
        weights = self._blend_weights(len(history))

        content = self._content_scores(history)
        collaborative = self._collaborative_scores(history)
        popularity = self.popularity

        hybrid = (
            weights["content"] * content
            + weights["collaborative"] * collaborative
            + weights["popularity"] * popularity
        )

        # buyer context for matching
        seen_prices = [
            self.products[self.index_by_id[i.product_id]].price
            for i in history
            if i.product_id in self.index_by_id
        ]
        buyer_avg_price = float(np.mean(seen_prices)) if seen_prices else None

        cat_counts: dict[str, float] = {}
        for i in history:
            idx = self.index_by_id.get(i.product_id)
            if idx is None:
                continue
            cat = self.products[idx].category
            cat_counts[cat] = cat_counts.get(cat, 0.0) + INTERACTION_WEIGHTS.get(
                i.interaction_type, 1.0
            )
        top_categories = [c for c, _ in sorted(cat_counts.items(), key=lambda kv: -kv[1])]

        purchased = {
            i.product_id for i in history if i.interaction_type == "PURCHASE"
        } if exclude_purchased else set()

        scored: list[Scored] = []
        for idx, product in enumerate(self.products):
            if product.id in purchased:
                continue
            relevance = float(hybrid[idx])
            match, components = self.matching_score(product, relevance, buyer_avg_price)
            parts = {
                "content": float(content[idx]),
                "collaborative": float(collaborative[idx]),
                "popularity": float(popularity[idx]),
            }
            components.update({f"score_{k}": round(v, 4) for k, v in parts.items()})
            scored.append(
                Scored(
                    product=product,
                    recommendation_score=round(relevance, 4),
                    matching_score=round(match, 4),
                    reason=self._reason(product, parts, weights, top_categories),
                    components=components,
                )
            )

        scored.sort(key=lambda s: s.matching_score, reverse=True)
        return scored[:top_n]

    def popular(self, top_n: int = 10) -> list[Scored]:
        """Pure popularity baseline - the control arm for the CTR experiment."""
        order = np.argsort(-self.popularity)[:top_n]
        return [
            Scored(
                product=self.products[i],
                recommendation_score=round(float(self.popularity[i]), 4),
                matching_score=round(float(self.popularity[i]), 4),
                reason="Popular on the marketplace",
                components={"popularity": round(float(self.popularity[i]), 4)},
            )
            for i in order
        ]

    def similar_products(self, product_id: int, top_n: int = 6) -> list[Scored]:
        """Content-similar items, used on the product-detail page."""
        idx = self.index_by_id.get(product_id)
        if idx is None or self.item_vectors is None:
            return []
        sims = cosine_similarity(self.item_vectors[idx], self.item_vectors).ravel()
        sims[idx] = -1
        order = np.argsort(-sims)[:top_n]
        return [
            Scored(
                product=self.products[i],
                recommendation_score=round(float(sims[i]), 4),
                matching_score=round(float(sims[i]), 4),
                reason=f"Similar to what you are viewing in {self.products[i].category}",
                components={"similarity": round(float(sims[i]), 4)},
            )
            for i in order
            if sims[i] > 0
        ]
