# Running the entire project

Windows, from nothing to a working demo. About 15 minutes the first time, 2
minutes every time after that.

Everything here runs **locally on Ganache** and needs no accounts, no keys and
no internet beyond the one-time installs. Deploying to the public Ethereum
testnet is a separate, optional procedure — see
[`SEPOLIA-DEPLOYMENT-WINDOWS.md`](SEPOLIA-DEPLOYMENT-WINDOWS.md).

---

## What you need installed

| | Check with | Get it from |
|---|---|---|
| Node.js 18+ | `node --version` | <https://nodejs.org> (LTS) |
| Python 3.10+ | `python --version` | <https://python.org/downloads> — tick **Add Python to PATH** |
| MetaMask | browser extension | <https://metamask.io/download> — only needed for STEP 7 |

If a command is "not recognised" after installing, **close PowerShell and open a
new window**. The PATH is only read at startup.

---

## ONE-TIME SETUP (first run only)

Open **PowerShell** and run these in order. The quotes matter — the folder name
contains two spaces.

### 1. Install dependencies

```powershell
cd "C:\Users\durga\OneDrive\Documents\Block  chain AI ONDC\blockchain"
npm install
```

*Takes 2–5 minutes. Ends with something like `added 1247 packages`. Deprecation
warnings are normal; red `ERR!` lines are not.*

```powershell
cd "C:\Users\durga\OneDrive\Documents\Block  chain AI ONDC"
pip install -r requirements.txt
```

*Ends with `Successfully installed ...` or `Requirement already satisfied` for
every package. If `pip` is not recognised, use `python -m pip install -r
requirements.txt`.*

### 2. Create your `.env`

```powershell
cd "C:\Users\durga\OneDrive\Documents\Block  chain AI ONDC"
Copy-Item .env.example .env
```

**The defaults run everything locally with no edits.** You only need to change
anything in `.env` if you later deploy to Sepolia.

---

## EVERY RUN — four windows, in this order

The order matters. The backend reads the contract addresses **once at startup**,
so the chain has to exist before it starts.

### WINDOW 1 — start the local blockchain

```powershell
cd "C:\Users\durga\OneDrive\Documents\Block  chain AI ONDC"
npm run chain
```

**Expected output:** a list of 10 accounts with private keys and balances of
1000 ETH, ending with:

```
RPC Listening on 127.0.0.1:8545
```

**Leave this window open.** Closing it destroys the chain and every contract on
it. Those private keys are printed publicly and control worthless local test
ether — never treat them as secrets, and never import a real key here.

### WINDOW 2 — deploy the contracts

Open a **new** PowerShell window.

```powershell
cd "C:\Users\durga\OneDrive\Documents\Block  chain AI ONDC"
npm run migrate
```

**Expected output** ends with a deployment summary and the two addresses:

```
=== Deployment summary ===
{
  "network": "development",
  "chainId": 1337,
  "contracts": {
    "TrustRegistry": "0xe78A0F7E...",
    "MarketplaceEscrow": "0x5b1869D9..."
  }
}

Summary
=======
> Total deployments:   2
> Final cost:          0.0555 ETH
```

**You do not need to copy these addresses anywhere.** The backend reads them
from the build artifacts automatically.

*On failure:* `Could not connect to your Ethereum client` means Window 1 isn't
running or isn't ready yet. Wait for `RPC Listening` and try again.

### WINDOW 3 — load the demo data

Same window as step 2 is fine.

```powershell
cd "C:\Users\durga\OneDrive\Documents\Block  chain AI ONDC\backend"
python scripts\seed.py --reset
```

**Expected output** ends with the demo logins:

```
  DEMO LOGINS   (password for every demo account: Demo@1234)
  Admin  : admin@ondcdemo.in
  Buyer  : buyer1@ondcdemo.in · buyer2@ondcdemo.in
  Seller : seller1@ondcdemo.in   (local test seller)

  Sellers in catalogue : 62      (1 demo + 61 dataset participants)
  Products             : 5,614
  Trust scores         : 62 recomputed
```

*This step downloads two public datasets (a few minutes the first time, cached
afterwards), verifies each file against the schema the pipeline expects, records
its SHA-256, and loads the catalogue, the sellers and their observed delivery
records. Drop `--reset` to keep existing data.*

*What it does **not** create: orders, disputes or blockchain records. Those exist
only when somebody uses the application, so those pages start empty — which is
the honest state, not a bug.*

*On failure:* `database is locked` or `readonly database` means the backend is
already running and holding the file. Stop it (Ctrl-C) and re-run.

### WINDOW 4 — start the application

```powershell
cd "C:\Users\durga\OneDrive\Documents\Block  chain AI ONDC"
python backend\main.py
```

**Expected output:**

```
========================================================================
  Blockchain-AI Enhanced ONDC Marketplace
========================================================================
  Environment     : development
  Database        : sqlite
  Fraud model     : marketplace-v1-<whichever model the trainer selected>
  Blockchain      : ganache -> connected
  TrustRegistry   : 0xe78A0F7E...
  Escrow          : 0x5b1869D9...
  API docs        : http://localhost:8000/docs
========================================================================
INFO:     Application startup complete.
```

Check that line reads **`connected`**, and that the addresses match what Window 2
printed.

**If it says `Cannot reach the Ethereum node`:** Window 1 is not running, or you
started the backend before the migration finished. Fix the order and restart the
backend — it caches the connection at startup and will not notice a chain that
appears later.

**Leave this window open.** This one process serves the API *and* the frontend —
there is no separate frontend build or server.

---

## Open it

<http://localhost:8000>

Log in with **`buyer1@ondcdemo.in`** / **`Demo@1234`**.

Interactive API documentation, all 50 endpoints: <http://localhost:8000/docs>

---

## What to click, to see the whole system work

A five-minute tour that touches every part of the assignment:

1. **Products page** — the "Recommended for you" strip. Each card shows a match
   score and a plain-language reason. That's the hybrid recommender plus the
   trust-weighted re-rank.
2. **Any product → seller trust score.** The number comes from the database; the
   badge next to it is the same score read back off the blockchain. They agree
   because the backend publishes every change.
3. **Place an order.** The risk model scores it before anything else happens. A
   low-risk order proceeds quietly; a held one tells you plainly that it has been
   paused, without showing you a probability.
4. **Pay with MetaMask** (see below) — the payment goes into the escrow
   contract, not to the seller.
5. **Confirm delivery** — escrow releases to the seller, on chain.
6. **Raise a dispute** on another order. The decision engine produces
   REFUND_BUYER, RELEASE_SELLER or ESCALATE_ADMIN with its reasoning shown, and
   the smart contract executes that outcome.
7. **Admin pages** — log in as `admin@ondcdemo.in`. Order risk, the ledger with
   every transaction hash and its gas, the issue queue, and the insights page
   carrying the full offline ranking evaluation.
8. **Risk sandbox** (`/risk-sandbox.html`) — change the inputs, watch the risk
   score move. Useful in a viva.

---

## STEP 7 — connecting MetaMask (for the payment step)

Only needed if you want to do the on-chain payment yourself. The rest of the app
works without it.

1. In MetaMask: network dropdown → **Add network manually**:
   - Network name: `Ganache Local`
   - RPC URL: `http://127.0.0.1:8545`
   - Chain ID: `1337`
   - Currency: `ETH`
2. Import an account: copy any private key from **Window 1**'s output →
   MetaMask → Account menu → **Import account** → paste.
3. In the app, click **Connect Wallet**.

Those keys are printed in your own terminal by a local simulator and control
nothing real. **Never import a key that holds real ether.**

---

## Verifying it all works — the test suites

```powershell
# Smart contracts (69 tests) - needs Window 1 running
cd "C:\Users\durga\OneDrive\Documents\Block  chain AI ONDC"
npm test
```

```powershell
# Backend + ML (134 tests) - no chain needed
cd "C:\Users\durga\OneDrive\Documents\Block  chain AI ONDC"
python -m pytest
```

```powershell
# Full end-to-end walkthrough (48 checks) - needs Windows 1 and 4 running
cd "C:\Users\durga\OneDrive\Documents\Block  chain AI ONDC"
python backend\scripts\e2e_demo.py
```

**Expected:** `69 passing`, `134 passed`, and `END-TO-END RESULT: 48/48 checks
passed`.

The end-to-end script is the best single thing to run in front of an examiner:
it registers users, places orders through the fraud gate, pays into escrow,
raises and resolves a dispute, and prints a real transaction hash at every
on-chain step.

---

## Retraining the ML models (optional)

The trained models are already in `ml/models/`, so the app runs without this.

```powershell
cd "C:\Users\durga\OneDrive\Documents\Block  chain AI ONDC"

python ml\fraud_detection\download_dataset.py         # ~150 MB, needs internet
python ml\fraud_detection\train_creditcard.py         # KPI 2, real ULB dataset
python ml\fraud_detection\train_order_risk.py       # the model the API serves
python ml\recommendation\evaluate_ranking.py        # KPI 3
```

Each writes its own metrics JSON to `ml/reports/`. Restart the backend afterwards
so it picks up the new model.

---

## Quick reference

| Need | Command | Folder |
|---|---|---|
| Start chain | `npm run chain` | project root |
| Deploy contracts | `npm run migrate` | project root |
| Reset demo data | `python scripts\seed.py --reset` | `backend` |
| Start app | `python backend\main.py` | project root |
| Contract tests | `npm test` | project root |
| Backend tests | `python -m pytest` | project root |
| End-to-end demo | `python backend\scripts\e2e_demo.py` | project root |
| Measure chain timing | `npm run perf` | project root |

---

## When something goes wrong

**"Blockchain: not connected" in the startup banner.**
Start order is Ganache → migrate → backend. The backend caches the chain
connection at startup, so restart it after any re-migration. (As an admin you
can also `POST /api/blockchain/reconnect` from `/docs`.)

**Contract addresses in the app don't match what the migration printed.**
Same cause — restart the backend.

**`database is locked` / `readonly database` during seeding.**
Stop the backend first, seed, then start the backend.

**`Could not connect to your Ethereum client` during migrate.**
Window 1 isn't running or hasn't printed `RPC Listening` yet.

**Port 8000 or 8545 already in use.**
Something from a previous run is still alive:
```powershell
Get-Process -Name node,python -ErrorAction SilentlyContinue | Stop-Process -Force
```
Then start again from Window 1.

**`npm` or `python` not recognised.**
Installed but not on PATH — close and reopen PowerShell. If it persists,
reinstall Python with **Add Python to PATH** ticked.

**PowerShell: "running scripts is disabled on this system."**
Only affects the `.ps1` deployment script, not the commands above:
```powershell
Set-ExecutionPolicy -Scope Process -ExecutionPolicy Bypass
```

**Fresh start from scratch.** Stop everything, then:
```powershell
cd "C:\Users\durga\OneDrive\Documents\Block  chain AI ONDC"
Remove-Item backend\ondc.db -ErrorAction SilentlyContinue
Remove-Item blockchain\build -Recurse -Force -ErrorAction SilentlyContinue
```
Then run Windows 1–4 again in order.
