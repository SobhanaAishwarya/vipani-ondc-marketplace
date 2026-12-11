# Blockchain layer

## Contracts

### `TrustRegistry.sol`

The tamper-evident reputation ledger.

| Function | Access | Purpose |
|---|---|---|
| `registerSeller(seller, profileHash, initialScore)` | oracle | register a seller, anchor a profile hash |
| `recordTransaction(seller, buyer, orderRef, amount, successful)` | oracle | record an outcome |
| `updateTrustScore(seller, newScore)` | oracle | publish a recomputed score |
| `recordDispute(seller, orderRef, outcome)` | oracle | anchor a dispute event |
| `recordFraudEvent(seller, orderRef, probabilityBps)` | oracle | anchor a fraud flag |
| `getTrustScore(seller)` / `getSeller(seller)` | public view | read |

Events: `SellerRegistered`, `TransactionRecorded`, `TrustScoreUpdated`, `DisputeRecorded`,
`FraudEventRecorded`, `OracleUpdated`, `OwnershipTransferred` — all with indexed addresses,
so a client can filter one seller's entire history.

**Access control.** `owner` manages the oracle set; `oracles` may write marketplace events.
A seller is not an oracle, so **a seller cannot write their own trust score** — the call
reverts. Tested directly.

**Replay protection.** `recordedTransactions[orderRef]` ensures an order reference can be
recorded once. Without it, an operator could inflate a seller's history by replaying one
successful order. Tested.

**Fraud probabilities are stored in basis points** (0–10000) rather than as a float, because
Solidity has no floating point and basis points store the probability exactly.

### `MarketplaceEscrow.sol`

Holds buyer funds and executes dispute outcomes.

```
buyer --createOrder{value}--> [contract holds the funds]
   buyer confirms  → confirmDelivery()  → funds to seller
   seller cancels  → cancelOrder()      → funds to buyer
   buyer disputes  → raiseDispute()     → funds stay locked
                     resolveDispute()   → refund / release / split
```

**Security properties, each with a test:**

| Property | Mechanism |
|---|---|
| Reentrancy | `nonReentrant` mutex **plus** checks-effects-interactions ordering |
| Double payment | an order id can only be funded once |
| Double refund / release | terminal status written before any transfer |
| Unauthorised resolution | `onlyArbiter` |
| Duplicate resolution | requires `Status.Disputed`, which the first call clears |
| Invalid inputs | explicit `require` on address, value and order reference |
| Recipient rejects ether | pull-over-push fallback via `pendingWithdrawals` |
| Stray ether | `receive()` reverts |

The reentrancy test deploys a genuine attacker contract
(`contracts/test/ReentrancyAttacker.sol`) whose `receive()` calls back into
`confirmDelivery` mid-payout, and asserts the re-entry failed. It is test-only and never
deployed by the migrations.

## Truffle

```bash
cd blockchain
npx truffle compile
npx truffle migrate --network development
npx truffle test --network development
npx truffle exec scripts/measure_performance.js --network development
```

`migrations/1_deploy_contracts.js` deploys `TrustRegistry`, then `MarketplaceEscrow` wired to
it, authorises the backend signer as oracle and arbiter, and writes
`build/deployment.json`.

**Addresses are never hard-coded.** The Python backend reads ABI *and* address from
`blockchain/build/contracts/*.json`, so a redeploy is picked up automatically. The frontend
gets them from the API.

### Offline compilation

If `truffle compile` cannot reach `binaries.soliditylang.org` (locked-down network, offline
machine), this project installs `solc@0.8.37` from npm and `truffle-config.js` resolves it
automatically via `resolveSolc()`. Same compiler, fetched through npm.

## The Python bridge

`backend/app/blockchain/client.py`.

**Rules enforced in this module:**

1. Addresses and ABIs are read from Truffle artifacts — nothing hard-coded.
2. The signer key comes from the environment only.
3. **No transaction hash is ever synthesised.** Every hash originates in a `web3` receipt.
4. Buyer payments are never signed here — the buyer signs in MetaMask; the backend only
   verifies the receipt.
5. Every failure returns `None`. An unreachable chain must never take the shop offline, and
   a failed write must never be reported as a success.

`_send()` estimates gas (+25% headroom), signs with a local key or dispatches through an
unlocked dev account, waits for the receipt, times the round trip, and returns `None` unless
`receipt.status == 1`.

## Verification

`POST /api/blockchain/record-transaction` does **not** trust the browser:

1. fetch `eth_getTransactionReceipt` for the reported hash;
2. require a receipt to exist;
3. require `status == 1`;
4. require `receipt.to` to be one of *our* contracts;
5. only then confirm the order, reading block number, gas and contract address **from the
   receipt**.

A fabricated hash gets 404; an unrelated real hash gets 400. Both are tested.

## MetaMask

`frontend/js/wallet.js` talks only to `window.ethereum`:

- `eth_requestAccounts` — connect (the only call that opens a popup unprompted)
- `eth_chainId` / `wallet_switchEthereumChain` / `wallet_addEthereumChain` — network handling
- `eth_sendTransaction` — the payment, signed by the user in MetaMask

**The frontend does no ABI encoding.** The backend builds the `createOrder` calldata from
the compiled ABI and ships it with the escrow handoff; other selectors come from
`GET /api/blockchain/status`. Hard-coding selectors in JavaScript was the original approach
and it produced wrong values — deriving them from the ABI removes that whole class of bug.

## Networks

| | Ganache (default) | Sepolia |
|---|---|---|
| Setup | none | RPC URL + funded account in `.env` |
| Block time | instant | ~12 s |
| Explorer | none | sepolia.etherscan.io |
| Ether | valueless, pre-funded | valueless, from a faucet |
| Use | development, tests, offline demo | realistic timing, shareable links |

Deploy to Sepolia:

```bash
cp .env.example .env         # fill in SEPOLIA_RPC_URL and DEPLOYER_PRIVATE_KEY
cd blockchain
npx truffle migrate --network sepolia
npx truffle exec scripts/measure_performance.js --network sepolia
```

Then set `BLOCKCHAIN_NETWORK=sepolia` and restart the backend. Explorer links appear
automatically.

**Never commit `.env`.** It is gitignored, and `.env.example` contains placeholders only.
