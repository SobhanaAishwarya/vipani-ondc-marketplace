# ONDC context, scope and limitations

## What ONDC is

The Open Network for Digital Commerce is an initiative backed by India's Department for
Promotion of Industry and Internal Trade. Its goal is to unbundle e-commerce: instead of
buyers being locked into one platform's sellers, any buyer-side application can discover and
transact with any seller-side application over an open, protocol-based network built on the
**Beckn** protocol.

The network roles are, broadly:

| Role | Meaning |
|---|---|
| Buyer App (BAP) | the application a consumer uses |
| Seller App (BPP) | the application a merchant lists through |
| Gateway | routes discovery requests across the network |
| Registry | the directory of participants |

## What this project actually is

**An ONDC-inspired marketplace that demonstrates the architectural concepts.** It is not
connected to the ONDC network.

Stated unambiguously, because the assignment requires it:

> This system does **not** call ONDC APIs. It does **not** implement the Beckn protocol
> (`/search`, `/select`, `/init`, `/confirm`, `/status`, `/issue`). It is **not** registered
> on the ONDC registry and holds no network participant credentials. No claim of production
> ONDC integration is made anywhere in this project.

The same disclaimer is returned by `GET /api/health` and displayed on the landing page, so
nobody can encounter the running system and mistake it for a network integration.

## Why the ONDC framing still matters technically

Every problem this project solves is sharper in an open network than in a closed platform:

| Closed platform | Open network | What this project builds |
|---|---|---|
| The platform vouches for its sellers | Buyer app and seller app may have no relationship | A shared on-chain trust registry no single participant owns |
| The platform screens fraud with its own data | Neither side sees the whole picture | An AI fraud gate at the transaction layer |
| The platform adjudicates disputes | Who adjudicates across two independent apps? | Smart-contract escrow + a transparent decision engine |
| The platform owns the catalog | Discovery spans many sellers | Matching that weighs trust and fraud risk, not just relevance |

So the blockchain component is not decoration. In a single-operator marketplace a database
would be strictly better. It earns its place precisely because ONDC is a network of mutually
untrusting participants.

## Concept mapping

| ONDC concept | This implementation |
|---|---|
| Buyer App (BAP) | The buyer-facing frontend |
| Seller App (BPP) | Seller dashboard, product management, order queue |
| Network participant registry | `sellers` table + `TrustRegistry.registerSeller` on chain |
| Discovery / search | `GET /api/products` with search, category and trust filters |
| Catalog matching | Hybrid recommender + buyer–seller matching score |
| Order lifecycle | `CREATED → AWAITING_PAYMENT → CONFIRMED → SHIPPED → DELIVERED → COMPLETED` |
| Settlement | `MarketplaceEscrow` holding funds until delivery is confirmed |
| Issue and grievance management | Dispute engine + escrow-executed resolution |
| Network participant reputation | 0–100 trust score, mirrored on chain |

## What it would take to make this real

1. Register as a network participant and obtain ONDC credentials.
2. Implement the Beckn protocol endpoints and the signed-request scheme ONDC requires
   (Ed25519 request signing, registry key lookup).
3. Map the internal catalog to ONDC's schema.
4. Integrate a real payment and settlement rail; INR settlement does not happen in ether.
5. Replace the simulated fraud training data with real network transaction outcomes.
6. Legal review of the dispute mechanism, and an arbitration design not controlled by one
   operator.

## Other honest limitations

- Order amounts are converted to test ether at an arbitrary demo rate purely to keep faucet
  amounts small. This is not a currency mechanism.
- There are no product ratings: neither source dataset publishes them, so the interface
  says so rather than showing a number. Seller ratings are real imported review scores.
- There is no delivery/logistics integration, so "shipped" and "delivered" are status
  transitions a seller and buyer assert, not tracked events.
- All marketplace data shipped with the project is demo data, flagged `is_demo` in every row.
