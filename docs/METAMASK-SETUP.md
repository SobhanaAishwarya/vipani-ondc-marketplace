# Connecting MetaMask to the local blockchain

This is the one manual step in the demo. It takes about 5 minutes and you only
do it once — MetaMask remembers the network and the account afterwards.

## Why this step exists

The whole point of the escrow design is that **the buyer signs their own
payment**. The server never holds the buyer's key and cannot move their money.
So when the app asks for a payment, it hands the transaction to MetaMask, and
MetaMask asks you to approve it.

For that to work, MetaMask needs to know two things it doesn't know yet:

1. **Where your blockchain is.** MetaMask ships knowing about Ethereum mainnet
   and a few public testnets. Your Ganache chain is running on your own laptop
   at `127.0.0.1:8545`, so you have to tell MetaMask it exists.
2. **Which account you are.** Ganache created 10 accounts with 1000 ETH each.
   MetaMask doesn't know about any of them until you import one.

---

## PART 1 — Get a private key from Ganache

Go to **Window 1** — the PowerShell window running `npm run chain`. Scroll to
the top of its output. It looks like this:

```
ganache v7.9.2 (@ganache/cli: 0.10.2, @ganache/core: 0.10.2)
Starting RPC server

Available Accounts
==================
(0) 0x90F8bf6A479f320ead074411a4B0e7944Ea8c9C1 (1000 ETH)
(1) 0xFFcf8FDEE72ac11b5c542428B35EEF5769C409f0 (1000 ETH)
(2) 0x22d491Bde2303f2f43325b2108D26f1eAbA1e32b (1000 ETH)
...

Private Keys
==================
(0) 0x4f3edf………3b1d   (yours will differ - copy from YOUR terminal)
(1) 0x6cbed1………b2a1   (yours will differ - copy from YOUR terminal)
(2) 0x6370fd………620c   (yours will differ - copy from YOUR terminal)
...
```

**Copy the private key labelled `(1)`** — the second one.

Select it with the mouse and press Enter (that copies in PowerShell), or
right-click the selection.

### Why key (1) and not (0)?

Account `(0)` is the one Truffle deployed the contracts with. It is the
contract owner, the trust-score oracle and the dispute arbiter. Using it as the
buyer as well would work, but it muddles the demo: you want to show that the
buyer is an ordinary user with no special powers. Account `(1)` is a clean
stranger.

### Is it safe to paste a private key into MetaMask?

Yes, for these specific keys. Ganache prints them in plain text in your own
terminal precisely because they are throwaway. They exist only inside the
simulator running on your laptop, they control test ether with no value, and
they stop existing the moment you close Window 1.

**The habit that matters:** never do this with a key that holds real ether. The
reason this is fine is that these keys are already public, not that pasting keys
is generally fine.

---

## PART 2 — Add the Ganache network to MetaMask

1. Open MetaMask (the fox icon; pin it to your Chrome toolbar if it's hidden
   behind the puzzle-piece icon).
2. Click the **network selector** at the top-left. It currently says
   "Ethereum Mainnet".
3. Click **Add a custom network** (older versions: **Add network** → then
   **Add a network manually** at the bottom of the list).
4. Fill in exactly these four fields:

   | Field | Value |
   |---|---|
   | Network name | `Ganache Local` |
   | Default RPC URL | `http://127.0.0.1:8545` |
   | Chain ID | `1337` |
   | Currency symbol | `ETH` |

   Leave the block explorer URL blank — a local chain has no explorer.

5. Click **Save**.

**Expected result:** MetaMask switches to `Ganache Local` and the balance shows
`0 ETH` (you haven't imported an account yet).

### If it refuses to save

- **"Could not fetch chain ID. Is your RPC URL correct?"** — Window 1 is not
  running, or it hasn't finished starting. Check it says
  `RPC Listening on 127.0.0.1:8545`, then try again.
- **"This chain ID is currently used by the localhost network."** — MetaMask
  already has a `Localhost 8545` entry. Use that one instead; just check its
  chain ID is 1337 and edit it if not.
- Use `127.0.0.1`, not `localhost`. Some MetaMask builds refuse the latter.

---

## PART 3 — Import the account

1. In MetaMask, click the **account icon** at the top-right (the coloured
   circle).
2. Click **Add account or hardware wallet**.
3. Click **Import account**.
4. Leave the type as **Private Key**, paste the key you copied from Window 1,
   and click **Import**.

**Expected result:** a new account appears, holding **1000 ETH**, and its
address matches `(1)` in the Ganache list —
`0xFFcf8FDEE72ac11b5c542428B35EEF5769C409f0` if you used the standard
deterministic setup.

Rename it if you like: click the three dots next to the account name →
**Account details** → click the name → type `Ganache Buyer`.

**If the balance shows 0 ETH:** you are on the wrong network. Switch to
`Ganache Local` in the network dropdown.

---

## PART 4 — Connect the wallet in the app

The wallet is asked for at **checkout**, not in the header. A shopper browsing
the catalogue is never prompted, which is deliberate: nobody should have to
connect a wallet to look at products.

1. Go back to the marketplace tab (`localhost:8000`).
2. **Refresh the page** — MetaMask only announces itself on page load.
3. Put something in the cart, go to **Checkout**, fill in the delivery details
   and click **Place order**. The order is risk-scored first; no money moves yet.
4. On the payment step, click **Connect wallet**.
4. MetaMask pops up asking which account to connect. Tick your Ganache account
   and click **Connect**, then **Confirm**.

**Expected result:** the button changes to show a shortened version of your
address, e.g. `0xFFcf…09f0`.

This step only shares your public address. MetaMask never gives a website your
private key, and this app has no code that could ask for one.

---

## PART 5 — Pay

Open your order's payment panel again (Orders page → the pending order, or place
a fresh one).

Click **Confirm & pay**. A MetaMask window opens. **Read it before
confirming** — this is the habit that protects you on a real network:

| What it shows | What it should say |
|---|---|
| **To** | The escrow contract address shown in the panel — *not* the seller's address |
| **Amount** | The exact ETH figure from the panel, e.g. `0.00073866` |
| **Network** | Ganache Local |
| **Gas fee** | A fraction of an ETH — it's free test ether |

The "To" line is the important one. It's what proves the money goes into escrow
rather than straight to the seller. If it showed a seller address, the escrow
design would be a fiction.

Click **Confirm**.

---

## What happens next, and why it takes a moment

1. **MetaMask signs the transaction with your private key and broadcasts it.**
   The key never leaves your browser.
2. **Ganache mines it** — instantly, locally.
3. **The app sends the transaction hash to the backend.**
4. **The backend independently fetches the receipt from the chain** and checks
   it succeeded, that it touched the escrow contract, and that the amount
   matches. It does not take the browser's word for any of this.
5. **The order is confirmed** and the transaction hash is stored.

The panel moves from step 3 to step 5, and the **"NOT ON CHAIN YET"** badge on
the right becomes a real transaction hash. That hash is genuine — the backend
read it off the chain, it was not generated by the app.

---

## Then finish the demo

**Release the escrow:** Orders page → your order → **Confirm delivery**. The
funds move from the contract to the seller, on chain. Watch the seller's trust
score afterwards — a completed transaction feeds into it, and the new score is
published to the TrustRegistry contract.

**Run a dispute:** place and pay for a second order, then raise a dispute on it
instead of confirming delivery. Describe a problem in the evidence box. The
decision engine weighs seven factors and returns REFUND_BUYER, RELEASE_SELLER or
ESCALATE_ADMIN, showing its reasoning, and the smart contract executes it.

**See the audit trail:** sign out, log in as `admin@ondcdemo.in` /
`Demo@1234`, and open the blockchain page. Every on-chain write the demo
produced is listed with its hash, block number and event type.

---

## Troubleshooting

### "Nonce too high" when you try to pay

The classic Ganache + MetaMask problem. MetaMask remembers how many
transactions your account has sent; restarting Ganache resets the chain to zero
but MetaMask doesn't know that, so it sends a transaction numbered far in the
future and Ganache rejects it.

**Fix:** MetaMask → Settings → **Advanced** → **Clear activity tab data** →
confirm. Your funds are untouched; only the local transaction history is
cleared. Then retry the payment.

Do this every time you restart Ganache.

### "Insufficient funds"

You're on the wrong network, or the wrong account is selected. The Ganache
account should show ~1000 ETH. Check the network dropdown says `Ganache Local`.

### MetaMask doesn't pop up when you click Pay

- Check the MetaMask icon for a badge with a number — the request may be queued
  behind another pending confirmation. Click the icon to see it.
- Refresh the page and click **Connect wallet** again.
- Make sure you're on `localhost:8000` and not some other port.

### "Internal JSON-RPC error"

Usually Ganache has stopped. Check Window 1 is still running. If you restarted
it, you also need to re-run `npm run migrate` and restart the backend — the
contracts from the old chain no longer exist.

### The payment succeeds but the order stays pending

The backend couldn't verify the receipt. Check Window 4's output for the error.
The most common cause is the backend pointing at a different chain than
MetaMask — both must be on chain ID 1337, with the contract addresses matching
what `npm run migrate` last printed.
