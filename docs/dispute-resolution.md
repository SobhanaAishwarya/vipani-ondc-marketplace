# Automated dispute resolution

> **This is an academic automated dispute-resolution mechanism built for a student project.
> It is not legally binding arbitration and makes no claim to be.** A real system would need
> legal review, a genuine appeals process, and arbitration that does not sit under a single
> operator's control.

## The flow

```
buyer raises a dispute
        ↓
funds LOCK in MarketplaceEscrow (status → Disputed)
        ↓
decision engine gathers seven pieces of evidence
        ↓
        ├── score ≥ +0.35  → REFUND_BUYER     → escrow refunds the buyer
        ├── score ≤ −0.35  → RELEASE_SELLER   → escrow pays the seller
        └── otherwise      → ESCALATE_ADMIN   → funds stay locked, a human decides
        ↓
outcome anchored in TrustRegistry.recordDispute()
        ↓
seller's trust score recomputed
```

## The decision engine

`backend/app/services/dispute_service.py`. Each piece of evidence becomes a signed vote in
`[−1, +1]`, where **+1 favours the buyer** and **−1 favours the seller**. The votes are
weighted and summed.

| Evidence | Weight | Favours the buyer when… |
|---|---|---|
| Order status | 0.28 | the order was paid but never shipped |
| Seller trust score | 0.20 | the seller's score is low |
| Fraud score on the order | 0.14 | the order was scored risky at checkout |
| Seller's dispute history | 0.12 | the seller loses disputes often |
| Buyer's dispute history | 0.14 | *(inverted)* the buyer rarely disputes |
| Evidence quality | 0.07 | the buyer's submission is more substantive than the seller's reply |
| Order value | 0.05 | *(inverted)* very large orders are pushed toward escalation |

The weights sum to exactly 1.0 — asserted by a unit test, so the table above cannot silently
drift from the code.

### Order-status votes

| Status | Vote | Reading |
|---|---|---|
| `CONFIRMED` | +0.85 | paid but never shipped — strongly favours the buyer |
| `CANCELLED` | +0.60 | |
| `FRAUD_FLAGGED` | +0.40 | |
| `DISPUTED` | +0.30 | |
| `SHIPPED` | +0.25 | in transit — genuinely ambiguous |
| `AWAITING_PAYMENT` | +0.20 | |
| `DELIVERED` | −0.55 | marked delivered — leans seller |
| `COMPLETED` | −0.75 | |

### Evidence quality — a contest, not a one-sided score

A deliberately simple and transparent proxy: `min(1, words/40)`, plus 0.3 if the text
mentions tracking, a receipt, a photo, an invoice, a screenshot, a courier or an email. It
rewards specificity over length. It is not an NLP model and is not presented as one.

Crucially the vote is the **difference** between the two submissions:

```
evidence_vote = buyer_evidence_quality − seller_response_quality      ∈ [−1, +1]
```

Scoring the buyer's evidence in isolation would mean a seller who answers in detail gains
nothing from doing so, which makes the right of reply decorative. Scoring the difference
means answering well genuinely moves the decision toward the seller — and a regression test
(`test_a_detailed_seller_response_moves_the_decision_toward_the_seller`) asserts exactly
that, so the property cannot silently regress.

### The seller's right of reply

`POST /api/disputes/{id}/respond` lets the seller named in a dispute put their side:

- Only that seller may respond — the buyer and unrelated sellers get 403.
- A seller may respond **once**; a second attempt is rejected with 409, so a seller cannot
  keep revising their account after seeing how the engine reacted.
- Responses close once a dispute is `RESOLVED` and the funds have moved.
- The response is hashed with keccak256 exactly like the buyer's evidence, so it cannot be
  altered after the fact.
- If the case is still open, **the engine re-runs with both submissions weighed against
  each other** and the outcome is recorded as "Reassessed after the seller responded".

Admins see both submissions, both hashes and both quality scores side by side in the
dispute dashboard.

### Why there is an escalation band

Two thresholds, not one. A score between −0.35 and +0.35 means the evidence genuinely does
not point clearly either way, and the responsible action for an automated system is to hand
the case to a human rather than guess. Orders above ₹100,000 are escalated regardless of
score.

This is the design point most worth defending in a viva: **an automated system that knows
when to abstain is better than one that always produces an answer.**

## Execution on chain

Once decided, `apply_resolution()`:

1. updates the dispute and order rows;
2. calls `MarketplaceEscrow.resolveDispute(orderId, resolution, buyerBps)` — the contract
   moves the actual money;
3. calls `TrustRegistry.recordDispute(seller, orderRef, outcome)` to anchor the outcome;
4. recomputes the seller's trust score, which now reflects the new dispute record.

The escrow contract enforces what the backend cannot: `resolveDispute` is `onlyArbiter`,
requires the order to be in `Disputed` status, and writes a terminal status **before**
transferring anything — so a duplicate or reentrant call reverts. Six contract tests cover
exactly this.

## Contract-level protections

| Attack | Defence |
|---|---|
| Double payment | an order id can only be funded once (`Status.None` check) |
| Double refund / double release | terminal status written before any transfer |
| Unauthorised resolution | `onlyArbiter` modifier |
| Reentrancy | `nonReentrant` mutex **and** checks-effects-interactions ordering |
| Invalid order / address / amount | explicit `require` on every input |
| Recipient rejects ether | pull-over-push: the amount is credited to `pendingWithdrawals` |
| Stray ether | `receive()` reverts — every wei must belong to an identifiable order |

## Limitations

- A single admin key resolves escalated cases. A production system would want multi-sig or
  a decentralised arbitration panel.
- Evidence quality is heuristic, not semantic.
- There is no appeal path once a resolution executes on chain.
- The weights are chosen by judgement, not learned from adjudicated outcomes.
