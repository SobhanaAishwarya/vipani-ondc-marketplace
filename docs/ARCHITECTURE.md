# Architecture

How the pieces fit, and — the part that matters most in this project — how they
are connected to each other rather than sitting side by side.

`docs/architecture-diagrams.md` has the component diagrams; this document is the
reasoning.

---

## The shape of the system

```
                          BUYER'S BROWSER
             product UI  ·  cart  ·  checkout  ·  wallet
                     │                        │
              fetch (JWT)               window.ethereum
                     ▼                        │
        ┌────────────────────────────┐        │
        │       FastAPI backend      │        │
        │  auth · catalogue · orders │        │
        │  trust · risk · disputes   │        │
        │  provenance · analytics    │        │
        └──┬───────────┬──────────┬──┘        │
           │           │          │           │
     ┌─────▼────┐ ┌────▼─────┐    │ web3      │ signed tx
     │ database │ │  models  │    │           │
     │ SQLite   │ │ risk +   │    ▼           ▼
     │          │ │ ranking  │  ┌──────────────────────┐
     └──────────┘ └──────────┘  │   Ethereum (test)    │
           ▲                    │  TrustRegistry       │
           │                    │  MarketplaceEscrow   │
    ingestion pipelines         └──────────────────────┘
    (public datasets,
     checksummed)
```

---

## The integration, which is the point

A blockchain project, a fraud project and a recommender project that do not
touch each other would be three projects. These are wired into one path:

**1. Discovery.** A search returns catalogue items ranked by the hybrid
recommender. The ranking is then adjusted by a matching score that folds in the
seller's trust — **the on-chain trust score is a ranking feature**, so a seller
who delivers is easier to find. A risk penalty subtracts from the same score.

**2. Order.** Placing an order builds a feature vector from this marketplace's
own history — the seller's prior orders and failure rate, the category's failure
rate, the buyer's history, the price against the category norm — and scores it
with the order-risk model **before any money moves**. A high score holds the
order and writes the event to the trust registry, so the decision itself is
auditable.

**3. Payment.** The backend builds the escrow calldata and hands it to the
browser ready to sign, so the page never encodes a contract call itself. The
buyer signs in their wallet. The backend then reads the escrow back from the
contract and binds it to the order on five points before confirming anything.

**4. Fulfilment.** Confirming delivery is the buyer's signature releasing the
escrow. The backend verifies the receipt, then recomputes the seller's trust
score and publishes the new value on chain.

**5. Dispute.** Reporting an issue freezes the escrow and anchors a hash of the
buyer's account of events. The decision engine weighs order status, seller
record, order risk score, both parties' histories and the substance of both
submissions. The outcome moves the funds through the contract and is recorded in
the registry.

Each arrow carries something real. Remove the chain and the trust score has no
public record; remove the risk model and the order gate disappears; remove the
recommender and discovery falls back to popularity. They are not decorations on
each other.

---

## Layers

### Frontend

Static HTML, CSS and JavaScript — no framework, no build step, so the whole
interface runs from a folder. One stylesheet holds the design tokens and every
component; one script holds the API client, session, cart and component layer.
Pages are thin.

The separation that governs the interface: **technical information appears where
somebody is asking for it, and nowhere else.** A product card carries a name, a
price, a seller and a picture. Trust scores live on the seller panel, risk lives
in the admin dashboard, transaction hashes live on the receipt. A shopper never
meets a model version.

### Backend

FastAPI with SQLAlchemy 2.0. Routers by domain: `auth`, `products`, `orders`,
`blockchain`, `recommendations`, `fraud`, `trust`, `sellers`, `disputes`,
`analytics`, `admin`, `data-sources`. Services hold the logic that more than one
router needs — trust, risk, recommendation, dispute.

The rule the routes follow: a route validates and authorises, a service decides,
and the database layer stores. Nothing about a decision lives in a route
handler.

### Data layer

Every record that represents the world carries its provenance —
`source_type`, `source_name`, `source_id`, `source_url`, `source_license`,
`retrieved_at`, `is_demo` — and every ingestion run writes an audit row with the
SHA-256 of the file it read. That record is public at `/api/data-sources`, which
is what makes "we used real data" a checkable statement rather than a claim.

### ML

Pure Python, no database dependency, so each piece is unit-testable on its own.
The engine takes records and interactions; the service loads them. The feature
contract for the risk model is a single shared module, so training and serving
can never compute features differently — a silent and common source of wrong
predictions.

### Chain

Two contracts (`docs/SMART_CONTRACTS.md`). The backend holds an oracle key for
trust writes; buyers sign their own payments, disputes and releases, because
those are their acts and not the platform's.

---

## Where this is ONDC-*inspired* rather than ONDC

The architecture follows the ideas behind the Open Network for Digital Commerce:
discovery separated from the seller, a seller's record travelling with them
rather than belonging to one marketplace, and settlement that neither party
controls alone.

**The protocol layer is out of scope.** There is no BAP, BPP, gateway, registry,
request signing or IGM issue lifecycle. The buyer application talks directly to
one backend. The brief asks for "core concepts from the research paper" --
decentralised trust scoring, AI fraud detection, intelligent matching and
automated dispute resolution -- and no KPI mentions BAP, BPP or the gateway. The
protocol layer was therefore scoped out deliberately, not left undone, and no
part of the system or its documentation claims otherwise.

Joining the real network needs a whitelisted domain, a CA-issued certificate and
certification that an academic project cannot obtain, which is why the honest
version is to model it locally and say so.

---

## Deliberate constraints

| Choice | Why |
|---|---|
| No frontend framework | the interface has to run from a static folder during a demo with no build step and no network |
| No webfont | the interface must render identically with the network off |
| SQLite by default | one file, no service to start; the code is engine-agnostic |
| Trust computed off chain, published on chain | computing it on chain would cost gas for arithmetic that needs no consensus; publishing it is what makes it checkable |
| Evidence hashed, not stored on chain | proves nothing was altered without publishing anybody's dispute |
| Features shared between training and serving | so a model can never be served a vector in a different order from the one it learned |
