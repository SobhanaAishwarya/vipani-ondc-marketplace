# Testing

Last full run: 24 September 2026. **125 backend tests and 69 contract tests
passing.**

```bash
cd backend    && python -m pytest tests -q        # 125 passed
cd blockchain && npx truffle test                 # 69 passing
```

---

## What is covered, and why those things

Tests here are written against the ways this system could be wrong in a way that
matters, not for a coverage number.

### Smart contracts — 69 tests

| File | Tests | What it proves |
|---|---|---|
| `trust_registry.test.js` | 25 | only an oracle may write a trust score; a seller cannot write their own; the owner may add and remove oracles; an order reference cannot be replayed; a dispute outcome cannot be recorded twice for the same dispute and outcome; a fraud event cannot be replayed; scores above 100 and probabilities above 10,000 bps are rejected |
| `marketplace_escrow.test.js` | 36 | funds move only through the documented state machine; a non-party cannot confirm, dispute or resolve; reentrancy is blocked; a payee that burns gas cannot grief the contract; withdrawals are pull-based; the timeout release works only after the delay |
| `sepolia_smoke.test.js` | 8 | the contracts behave identically on a public-testnet configuration, so a Sepolia deployment has a check waiting for it |

The adversarial cases use a purpose-built attacker contract
(`contracts/test/GasBurner.sol`) rather than asserting that the defence exists
in the source.

### Backend — 125 tests

| File | Focus |
|---|---|
| `test_auth.py` | registration, login, password hashing, JWT expiry, rate limiting, wallet ownership by signature, refusal to accept a wallet address at signup |
| `test_marketplace.py` | catalogue, search, filters, SQL-injection payloads bound as parameters, order creation, the risk gate, order status transitions, permissions |
| `test_escrow_binding.py` | the five checks that bind a submitted transaction to the order it claims to pay for — order reference, buyer wallet, seller wallet, amount, funded status — plus one-use evidence hashes |
| `test_chain_registration.py` | a seller is registered on chain lazily and their trust score reaches the ledger |
| `test_ml_and_logic.py` | the feature contract, smoothing behaviour, probability bounds, calibration saturation, band-to-decision agreement, the scoring endpoint as an evasion oracle |
| `test_provenance.py` | every record declares its source; demo rows are labelled; imported prices keep their currency; imported behaviour is reported as observed; low reviews are not counted as disputes; the public provenance endpoint matches the database |

### Tests that guard honesty, not just correctness

Some tests exist to stop the project drifting back into claims it cannot
support:

| Test | What it prevents |
|---|---|
| `test_seed_creates_no_orders_or_disputes` | the seed script inventing orders, disputes or recommendation impressions ever again — it fails if `Order(`, `Dispute(`, `RecommendationEvent(` or `random.choice` reappears in `seed.py` |
| `test_ingestion_never_substitutes_generated_data` | a pipeline silently generating rows when it cannot reach its source |
| `test_the_model_does_not_claim_to_detect_fraud` | the order-risk model's output being described as a fraud probability |
| `test_low_reviews_are_not_counted_as_disputes` | a 1-star review quietly becoming a dispute in the trust formula |
| `test_imported_price_keeps_the_currency_it_was_recorded_in` | a Brazilian real figure being served behind a rupee sign |
| `test_a_live_seller_has_no_imported_performance` | dataset behaviour leaking onto a seller who never had any |

### Integration

`backend/scripts/e2e_demo.py` walks the whole path against a running stack:
register → link a wallet by signature → publish a trust score on chain → score
an order → place an order → fund the escrow through a wallet → verify the
receipt → confirm delivery → release funds → raise a dispute → resolve it on
chain. It asserts at each step rather than printing and hoping.

### Front end

Verified in a real browser with Playwright rather than by assertion: every page
is loaded as a buyer, a seller and an administrator at 390 px, 768 px and
1380 px, capturing console errors and measuring horizontal overflow. The run
that produced the current interface reports **no console errors and no overflow
at any of the three widths**.

The payment path was walked end to end in the same way, with a stand-in wallet
that signs with a real key against the local chain — so the page's own wallet
code runs unmodified.

---

## Failure cases, deliberately

Testing only the happy path proves little. These are tested to fail correctly:

- a transaction that succeeded on chain but paid the wrong seller, the wrong
  amount, or referenced another order
- a second order presented with a transaction hash already used by the first
- a dispute raised by somebody who is not the buyer
- a trust write from an address that is not an oracle
- an escrow release to a contract that burns all the gas it is given
- a login attempted repeatedly from one address
- a wallet claimed without a signature, and with a signature from a different key
- a scoring request without a token
- an ingestion run whose source file is unreachable

---

## Running everything

```bash
# contracts (needs Ganache on 8545)
cd blockchain && npx truffle test --network development

# backend
cd backend && python -m pytest tests -q

# the ML pipelines, which write their own reports
python ml/fraud_detection/train_creditcard.py
python ml/fraud_detection/train_order_risk.py
python ml/recommendation/evaluate_ranking.py

# end to end, against a running stack
python backend/scripts/e2e_demo.py
```
