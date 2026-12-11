# Decentralized trust scoring

## The formula

A seller's trust score is the sum of five components, each with a fixed maximum, clamped to
0–100. The implementation is `compute_trust()` in
`backend/app/services/trust_service.py`; this document and that function are kept in step,
and the function is a pure function precisely so it can be unit-tested in isolation.

```
Trust Score = Transaction + Rating + Verification + Dispute + Fraud
```

### 1. Transaction component (max 35)

```
success_rate  = successful / (successful + cancelled)          ∈ [0, 1]
volume_factor = min(1, log10(1 + successful) / log10(51))      ∈ [0, 1]
component     = 35 × (0.70 × success_rate + 0.30 × volume_factor)
```

**Why both terms.** A seller with 2 perfect orders should not outrank one with 400 orders at
97%. Quality alone rewards the inexperienced; volume alone rewards the sloppy-but-busy. The
volume factor is logarithmic and saturates around 50 orders, so the first few orders move
the score a lot and the four-hundredth barely moves it at all.

### 2. Rating component (max 25)

```
component = 25 × (average_rating / 5)
```

Averaged across the seller's rated products, read live from the `products` table.

### 3. Verification component (max 15)

| Status | Points |
|---|---|
| `VERIFIED` | 15 |
| `PENDING` | 7 |
| `UNVERIFIED` | 0 |

Administrator-controlled. This is the one component a brand-new seller can influence
immediately, which matters for cold start.

### 4. Dispute component (max 15 — a penalty against the maximum)

```
dispute_rate = disputes / max(1, total_transactions)
loss_rate    = disputes_lost / max(1, disputes)
component    = 15 × (1 − min(1, 2.0 × dispute_rate)) × (1 − 0.5 × loss_rate)
```

The `2.0 ×` means a 50% dispute rate wipes the component out entirely. Losing disputes
costs more than merely having them: a seller who is disputed and vindicated is treated
differently from one who is disputed and found at fault.

### 5. Fraud-history component (max 10 — a penalty against the maximum)

```
component = 10 × (0.6 ^ fraud_flags)
```

Each confirmed fraud flag removes 40% of the remaining fraud credit: 10 → 6 → 3.6 → 2.16 →
1.30. The first flag hurts most and the penalty approaches, without ever quite reaching,
zero — so a seller is never permanently and irrecoverably destroyed by one incident, but
repeat offenders are effectively excluded.

### Cold start

A seller with no transactions, no disputes and no fraud flags cannot be scored by the
formula — every history-based component is zero, which would put an honest new seller at
the very bottom and guarantee they never receive a first order.

```
NEUTRAL_START = 50.0
final = NEUTRAL_START + (verification_component − 7.5) × 0.5
```

So a new seller starts at 50 ("no evidence yet"), nudged up to ~53.75 if verified and down
to ~46.25 if not. The moment any real history exists, the full formula takes over
completely.

## Worked example

A verified seller with 40 completed orders, 3 cancellations, 2 disputes (1 lost), 1 fraud
flag and a 4.2-star average:

| Component | Calculation | Value |
|---|---|---|
| Transaction | `35 × (0.70 × 40/43 + 0.30 × log10(41)/log10(51))` | 23.90 |
| Rating | `25 × 4.2/5` | 21.00 |
| Verification | VERIFIED | 15.00 |
| Dispute | `15 × (1 − 2×2/43) × (1 − 0.5×0.5)` | 8.68 |
| Fraud | `10 × 0.6¹` | 6.00 |
| **Total** | | **74.58** |

## When it is recalculated

`recalculate_seller_trust()` runs whenever an order reaches a terminal state
(`COMPLETED`, `DELIVERED`, `CANCELLED`, `REFUNDED`), whenever a dispute is resolved, and
whenever an administrator changes a verification status. It **recounts from the orders and
disputes tables** rather than incrementing a counter, so the score can never drift out of
step with the underlying data.

## The on-chain mirror

After every recalculation the score is published to `TrustRegistry.updateTrustScore()`.

- The **database** value is authoritative for the UI — it is precise and always available.
- The **chain** value is the tamper-evident audit record. Every change emits
  `TrustScoreUpdated(seller, previousScore, newScore, timestamp)`.
- The API returns both, plus `onchain_verified`, true when they agree within one point
  (the chain stores an integer). The product page shows a green "Matches the blockchain"
  badge when they do.

Publishing is **best-effort**. If the node is unreachable the marketplace carries on with
the database value and simply reports the score as not yet published. An unavailable
blockchain must never take the shop offline.

## Limitations

- The score is computed off chain, so the chain proves *what was published*, not that the
  computation was correct. Closing that gap needs an oracle network or on-chain computation.
- Seller ratings are real review scores imported with a seller's record from a public
  dataset; they are not ratings collected from purchases made on this marketplace, and the
  seller panel says which they are. Product-level ratings do not exist in either source.
- The weights are chosen by judgement, not fitted to data. A production system would tune
  them against realised dispute and chargeback outcomes.
