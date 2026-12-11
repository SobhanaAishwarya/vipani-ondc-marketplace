# Smart contracts

Two contracts, Solidity `^0.8.19` (built with 0.8.37), deployed with Truffle. `docs/blockchain.md`
covers the client side; this document is the contract layer itself.

---

## What goes on chain, and what does not

The chain is used for the things a chain is actually good for: a record that the
operator of this marketplace cannot quietly rewrite.

| On chain | Off chain |
|---|---|
| order reference (a keccak256 commitment, not the order) | the order, the buyer, the address |
| trust score and the counters behind it | the catalogue, the models, the evidence text |
| dispute state and outcome | the dispute conversation |
| keccak256 of submitted evidence | the evidence itself |
| timestamps and wallet addresses | everything personal |

Anchoring a hash rather than the text is the point: it proves later that nobody
edited an account of events, without publishing a word of it.

---

## 1. `TrustRegistry.sol`

The public record of what a seller has done.

### State

```
mapping(address => Seller) sellers        // profileHash, score, counters, registeredAt
mapping(bytes32 => bool)   recordedOrders // replay guard on transaction records
mapping(bytes32 => mapping(uint8 => bool)) recordedDisputeOutcomes
mapping(bytes32 => bool)   recordedFraudEvents
mapping(address => bool)   oracles
address owner
```

### Functions

| Function | Who | What it does |
|---|---|---|
| `registerSeller(seller, profileHash, initialScore)` | oracle | admits a seller with a hash of their profile and a starting score |
| `recordTransaction(seller, orderRef, successful)` | oracle | increments the successful or cancelled counter, once per order reference |
| `updateTrustScore(seller, newScore)` | oracle | publishes a recomputed score and emits the previous one |
| `recordDispute(seller, orderRef, outcome)` | oracle | records an outcome code; the dispute counter moves only when a dispute opens |
| `recordFraudEvent(seller, orderRef, probabilityBps)` | oracle | records a risk event in basis points |
| `setOracle(address, enabled)` / `transferOwnership(address)` | owner | key management |
| `getTrustScore`, `getSeller`, `isRegistered`, `sellerCount`, `sellerAt` | anyone | read the public record |

### The guards that matter

- **Only an oracle may write.** A seller cannot write their own score. This is
  the requirement about preventing unauthorised trust updates, and it is what
  makes the published number worth anything.
- **Replay is blocked three ways.** An order reference can be recorded once; a
  dispute outcome once per dispute *and* outcome; a fraud event once per order.
  Without these a single genuine event could be replayed to inflate a record.
- **Ranges are checked.** A score above 100 or a probability above 10,000 bps
  reverts rather than wrapping or being stored nonsensically.
- **`getTrustScore` reverts for an unknown seller** rather than returning zero,
  so "no record" cannot be mistaken for "a record of zero".

### The score itself

Computed off chain from observed behaviour and published here. The formula is
documented in `docs/trust-scoring.md` and is the same one the interface shows in
its breakdown — 35 points of transaction history, 25 of ratings, 15 of
verification, 15 of dispute record, 10 of risk history. Nothing about it is
random, and the components add up in public.

---

## 2. `MarketplaceEscrow.sol`

Holds the buyer's payment until the order is settled one way or the other.

### Lifecycle

```
createOrder ──▶ Funded ──┬──▶ confirmDelivery ─────▶ Released
                         ├──▶ releaseAfterTimeout ─▶ Released
                         ├──▶ cancelOrder ─────────▶ Refunded
                         └──▶ raiseDispute ─▶ Disputed ─▶ resolveDispute
                                                          ├─▶ Released
                                                          ├─▶ Refunded
                                                          └─▶ Split (bps)
```

### Functions

| Function | Who | What it does |
|---|---|---|
| `createOrder(seller, orderRef)` payable | buyer | escrows the payment against a commitment to one order |
| `confirmDelivery(orderId)` | buyer | releases the funds to the seller |
| `releaseAfterTimeout(orderId)` | anyone, after the delay | releases to the seller when the buyer never responds |
| `raiseDispute(orderId, evidenceHash)` | buyer | freezes the funds and anchors the evidence hash |
| `cancelOrder(orderId)` | buyer or seller, before delivery | refunds the buyer |
| `resolveDispute(orderId, resolution, buyerBps)` | arbiter | releases, refunds, or splits by basis points |
| `withdraw()` | payee | pulls a credited balance that a push could not deliver |
| `setArbiter`, `setTrustRegistry`, `setAutoReleaseDelay` | owner | configuration |
| `getOrder`, `getStatus` | anyone | read an escrow back |

### The guards that matter

- **Checks-effects-interactions plus a `nonReentrant` mutex** on every path that
  moves value. Proven against a purpose-built attacker contract
  (`contracts/test/GasBurner.sol`), not asserted in a comment.
- **Pull over push.** `_pay` forwards a 30,000 gas stipend; if the payee is a
  contract that burns it, the amount is credited for later withdrawal instead of
  reverting. A hostile payee cannot freeze anyone else's money.
- **`releaseAfterTimeout`** exists so a buyer who never confirms cannot strand a
  seller's funds forever. The default delay is 14 days and is owner-settable.
- **`orderRef` is a commitment.** It is `keccak256("ONDC-ORDER-{id}")`, computed
  by the server, which is what lets the backend verify later that a payment
  really belongs to the order it claims. Details in `docs/SECURITY.md`.
- **Split resolution takes basis points**, so a partial outcome is exact rather
  than rounded into somebody's favour.

### What is deliberately absent

No automatic financial logic decides anything on its own. The contract does not
read the risk model, does not judge evidence, and does not release funds on a
schedule other than the documented timeout. A dispute outcome is always the act
of an arbiter — which, in this prototype, is a single key and is described as
such rather than dressed up as decentralised governance.

---

## Events

Every state transition emits one, because an event log is the part of a contract
that an outside observer can actually follow:

`SellerRegistered`, `TransactionRecorded`, `TrustScoreUpdated`,
`DisputeRecorded`, `FraudEventRecorded`, `OracleUpdated`,
`OwnershipTransferred`, `OrderCreated`, `DeliveryConfirmed`, `FundsReleased`,
`FundsRefunded`, `DisputeRaised`, `DisputeResolved`, `OrderCancelled`,
`AutoReleased`, `WithdrawalCredited`, `Withdrawn`, `ArbiterUpdated`,
`AutoReleaseDelayUpdated`.

The backend reads `OrderCreated` to learn the escrow id rather than trusting the
client to report it.

---

## Testing

69 tests, `blockchain/test/`. The breakdown and the adversarial cases are in
`docs/TESTING.md`.

```bash
cd blockchain && npx truffle test --network development
```

---

## Deployment

```bash
cd blockchain && npx truffle migrate --network development
```

Addresses are written to `build/deployment.json` and read from the build
artefacts by the backend, so no address is ever copied into `.env` by hand.
Sepolia is configured and prepared but **not deployed** — see
`docs/DEPLOYMENT.md`.
