# Deploying to Ethereum Sepolia from Windows

**Status of this document:** the project is fully implemented and fully tested on
a local Ganache chain. Sepolia deployment has **not** been performed. This guide
is the procedure for performing it, on your own Windows laptop, from a clean
start.

```
LOCAL IMPLEMENTATION : COMPLETE
SEPOLIA DEPLOYMENT   : NOT YET PERFORMED
SEPOLIA TESTING      : NOT YET PERFORMED
```

Nothing in this guide asks you to reveal a private key to anyone, and no script
in this project ever prints one.

---

## Before you start

| | |
|---|---|
| **Time** | 45–75 minutes, most of it waiting for a faucet |
| **Cost** | Nothing. Sepolia ether is free and has no monetary value |
| **You need** | Windows 10/11, an internet connection, a browser |
| **Shell** | Windows PowerShell (not Command Prompt) |

Three rules that matter more than anything else here:

1. **Create a brand-new MetaMask account for this.** Never use an account that
   has ever held real ether.
2. **Never paste a private key into a chat window, an email, a screenshot, or a
   report.** Not into this conversation either.
3. **Never commit `.env`.** It is already in `.gitignore`; leave it there.

### Open PowerShell in the project folder

Every command below says which folder to run it in. To get there:

```powershell
cd "C:\Users\durga\OneDrive\Documents\Block  chain AI ONDC"
```

Adjust the path if your copy is somewhere else. The quotes matter — the folder
name contains spaces.

If PowerShell refuses to run the project's script later on, run this once per
window (it changes nothing permanently):

```powershell
Set-ExecutionPolicy -Scope Process -ExecutionPolicy Bypass
```

---

## STEP 1 — Create a fresh MetaMask wallet

**Where:** your browser. No commands.

1. Install MetaMask from <https://metamask.io/download> if you do not have it.
2. Open MetaMask. If this is a brand-new install, choose **Create a new wallet**
   and follow the prompts. Write the secret recovery phrase on paper.
3. If you already use MetaMask for anything real, do **not** reuse that account.
   Click the account icon (top right) → **Add account or hardware wallet** →
   **Add a new account** → name it `ONDC Sepolia Test` → **Create**.
4. Make sure the new account is the one selected.

**Expected result:** MetaMask shows an account named `ONDC Sepolia Test` with a
balance of 0 ETH.

**Why a fresh account:** you are about to put this account's private key into a
file on disk. Anything that key controls is at risk. A fresh account controls
nothing.

---

## STEP 2 — Show Sepolia in MetaMask

**Where:** MetaMask.

1. Click the network dropdown at the top left (it probably says "Ethereum
   Mainnet").
2. Toggle **Show test networks** on.
3. Select **Sepolia**.

**Expected result:** the network dropdown reads **Sepolia** and the balance
reads `0 SepoliaETH`.

**If Sepolia is not listed:** Settings → Advanced → **Show test networks** →
on. Then repeat.

---

## STEP 3 — Copy your account address

**Where:** MetaMask.

Click the account name at the top. The address is copied to your clipboard. It
looks like `0x3f2a...9C41` — 42 characters starting with `0x`.

Paste it somewhere temporary (Notepad). You will need it twice.

**This address is public information.** It is safe to share, safe to put in your
report, and safe to paste into a faucet. The *private key* is the secret; the
address is not.

---

## STEP 4 — Get Sepolia ETH from a faucet

**Where:** your browser.

You need about **0.05 SepoliaETH**. Deployment costs roughly 0.03 and the smoke
tests roughly 0.01.

Try these in order — faucets come and go, and most require a sign-in or a small
mainnet balance to deter abuse:

| Faucet | Notes |
|---|---|
| <https://cloud.google.com/application/web3/faucet/ethereum/sepolia> | Google account, 0.05 ETH/day, usually the easiest |
| <https://www.alchemy.com/faucets/ethereum-sepolia> | Free Alchemy account |
| <https://faucets.chain.link/sepolia> | GitHub sign-in |
| <https://www.infura.io/faucet/sepolia> | Free Infura account |

Paste your address from STEP 3, complete whatever check the faucet asks for, and
request the ether.

**Expected result:** within 30 seconds to 5 minutes, MetaMask shows a balance
like `0.05 SepoliaETH`.

**If nothing arrives:** confirm MetaMask is on **Sepolia** and not another
testnet, then try a different faucet from the list. Do not pay any site that
offers to sell you testnet ether.

---

## STEP 5 — Get a Sepolia RPC endpoint

**Where:** your browser.

Your laptop needs a way to talk to the Sepolia network. Infura and Alchemy both
give this away free.

**Infura:**

1. Sign up at <https://infura.io>.
2. **Create New API Key** → network *Web3 API* → name it `ONDC`.
3. On the key's page, in the **Endpoints** dropdown, choose **Sepolia**.
4. Copy the full URL. It looks like
   `https://sepolia.infura.io/v3/a1b2c3d4e5f6...`.

**Alchemy:** sign up at <https://alchemy.com>, create an app on *Ethereum* →
*Sepolia*, then **API Key** → copy the HTTPS URL.

**Expected result:** a URL in your clipboard beginning `https://sepolia.` and
ending in a long identifier.

**Treat this URL as a secret.** It contains your API key. Do not put it in your
report; write `https://sepolia.infura.io/v3/<redacted>` instead.

---

## STEP 6 — Export your private key from MetaMask

**Where:** MetaMask. **Do not show this screen to anyone. Do not screenshot it.**

1. Make sure the `ONDC Sepolia Test` account is selected.
2. Click the three dots (⋮) next to the account name → **Account details**.
3. Click **Show private key**, enter your MetaMask password, and hold the
   reveal button.
4. Copy the key. It is 64 hexadecimal characters.

**Expected result:** a 64-character string in your clipboard.

You will paste it into `.env` in STEP 8 and then never touch it again. Do not
paste it anywhere else — not into this chat, not into a document, not into a
report, and not into any website.

---

## STEP 7 — Install the project's dependencies

**Where:** PowerShell.

First check your tools:

```powershell
cd "C:\Users\durga\OneDrive\Documents\Block  chain AI ONDC"
node --version
npm --version
python --version
```

**Expected output:** three version numbers. Node should be `v18` or newer,
Python `3.10` or newer.

**If a command is not recognised:** install [Node.js LTS](https://nodejs.org)
and/or [Python](https://python.org/downloads) (tick *Add Python to PATH* during
install), then **close and reopen PowerShell**.

Now install:

```powershell
cd "C:\Users\durga\OneDrive\Documents\Block  chain AI ONDC\blockchain"
npm install
```

**Expected output:** a few minutes of scrolling, ending with a line like
`added 1247 packages`. Warnings about deprecated sub-dependencies are normal;
errors are not.

```powershell
cd "C:\Users\durga\OneDrive\Documents\Block  chain AI ONDC"
pip install -r requirements.txt
```

**Expected output:** ends with `Successfully installed ...` or
`Requirement already satisfied` for every package.

**On failure:** if `pip` is not recognised, use `python -m pip install -r
requirements.txt`.

---

## STEP 8 — Create and fill in your `.env`

**Where:** PowerShell, then Notepad.

**If you already have a working `.env` for Ganache, back it up first** so you
can switch back after the review, and edit the file you have rather than
overwriting it:

```powershell
cd "C:\Users\durga\OneDrive\Documents\Block  chain AI ONDC"
Copy-Item .env .env.ganache-backup
notepad .env
```

Only if you have no `.env` at all:

```powershell
Copy-Item .env.example .env
notepad .env
```

**Expected result:** Notepad opens a file full of comments and settings.

Change exactly these six lines (leave everything else alone):

```ini
BLOCKCHAIN_NETWORK=sepolia

SEPOLIA_RPC_URL=<paste the URL from STEP 5>

DEPLOYER_PRIVATE_KEY=<paste the key from STEP 6>

BACKEND_SIGNER_PRIVATE_KEY=<paste the same key again>

PLATFORM_SETTLEMENT_ADDRESS=<your account address from STEP 3>

JWT_SECRET=<any long random string of your own>
```

Notes:

- No quotes, no spaces around the `=`.
- **`PLATFORM_SETTLEMENT_ADDRESS` is required on Sepolia and optional on
  Ganache.** Sellers imported from the public dataset have no wallet of their
  own, so their escrow settles to the platform's settlement account. On Ganache
  the code falls back to the node's last unlocked account; Sepolia has no
  unlocked accounts at all, so without this set every dataset seller becomes
  unpayable and the checkout page will say the escrow is not ready. Use the
  address from STEP 3 — the same account is fine for an academic deployment.
  In production it would be a separate custodial account.
- `DEPLOYER_PRIVATE_KEY` and `BACKEND_SIGNER_PRIVATE_KEY` being the same value
  is the simplest correct setup: the account that deploys the contracts is also
  the account the backend uses to publish trust scores and dispute outcomes.
- Leave `BACKEND_SIGNER_ADDRESS` **blank**. The migration then makes the
  deploying account the oracle and arbiter automatically.
- For `JWT_SECRET`, generate one with:
  `python -c "import secrets; print(secrets.token_urlsafe(48))"`

Save and close Notepad.

Confirm `.env` will not be committed:

```powershell
cd "C:\Users\durga\OneDrive\Documents\Block  chain AI ONDC"
Select-String -Path .gitignore -Pattern "^\.env$"
```

**Expected output:** one line showing `.env`. If you get nothing, add a line
containing exactly `.env` to `.gitignore` before doing anything else.

---

## STEP 9 — Run the preflight check

**Where:** PowerShell.

```powershell
cd "C:\Users\durga\OneDrive\Documents\Block  chain AI ONDC\backend"
python scripts\preflight_sepolia.py
```

**What it does:** validates your `.env` without spending any gas — key shapes,
the RPC URL, whether the endpoint really is Sepolia (chain id 11155111), and
whether your account is funded. It derives your public address from your key in
memory to check the balance; it never prints, logs, or transmits the key itself.

**Expected output** ends with:

```
======================================================================
  RESULT: READY TO DEPLOY
  Next:  cd blockchain  &&  npx truffle migrate --network sepolia
======================================================================
```

**On failure:** it prints a numbered list of blocking problems, each saying what
to fix. Fix them and run it again. Nothing has been deployed, so there is no
cost to iterating here. See **Troubleshooting** below for the common ones.

---

## STEP 10 — Compile the contracts

**Where:** PowerShell.

```powershell
cd "C:\Users\durga\OneDrive\Documents\Block  chain AI ONDC\blockchain"
npx truffle compile
```

**What it does:** compiles `TrustRegistry.sol` and `MarketplaceEscrow.sol` with
Solidity 0.8.37 and writes ABIs and bytecode to `blockchain\build\contracts\`.

**Expected output:**

```
Compiling your contracts...
> Compiling .\contracts\MarketplaceEscrow.sol
> Compiling .\contracts\TrustRegistry.sol
> Artifacts written to ...\blockchain\build\contracts
> Compiled successfully using:
   - solc: 0.8.37+commit.f401782d...
```

**On failure:** a Solidity error names a file and a line number. The contracts
in this repository compile cleanly, so an error here almost always means an
edited file — restore it from the repository copy.

---

## STEP 11 — Deploy to Sepolia

**Where:** PowerShell. **This is the step that spends gas.**

The easy way, which runs the preflight, the compile, the migration and the smoke
suite in sequence:

```powershell
cd "C:\Users\durga\OneDrive\Documents\Block  chain AI ONDC"
.\deploy-sepolia.ps1
```

Or, if you would rather run the migration directly:

```powershell
cd "C:\Users\durga\OneDrive\Documents\Block  chain AI ONDC\blockchain"
npx truffle migrate --network sepolia
```

**What it does:** deploys `TrustRegistry`, then `MarketplaceEscrow` wired to the
registry's address, then writes both addresses into the build artifacts and into
`blockchain\build\deployment-sepolia.json`.

**How long:** 1–4 minutes. Sepolia produces a block every ~12 seconds and the
migration waits for confirmations. **Do not close the window and do not press
Ctrl-C** — an interrupted migration can leave you paying twice.

**Expected output** (your addresses and hashes will differ):

```
Starting migrations...
> Network name:    'sepolia'
> Network id:      11155111
> Block gas limit: 30000000

1_deploy_contracts.js
=====================

   Deploying 'TrustRegistry'
   -------------------------
   > transaction hash:    0x7c1e...
   > contract address:    0x5A2b...
   > block number:        4821993
   > gas used:            1489322
   > total cost:          0.00297 ETH

   Deploying 'MarketplaceEscrow'
   -----------------------------
   > transaction hash:    0x93af...
   > contract address:    0xC4d9...
   > gas used:            1731044

=== Deployment summary ===
{
  "network": "sepolia",
  "chainId": 11155111,
  "contracts": {
    "TrustRegistry": "0x5A2b...",
    "MarketplaceEscrow": "0xC4d9..."
  },
  "explorer": {
    "TrustRegistry": "https://sepolia.etherscan.io/address/0x5A2b...",
    "MarketplaceEscrow": "https://sepolia.etherscan.io/address/0xC4d9..."
  }
}

Summary
=======
> Total deployments:   2
> Final cost:          0.0301 ETH
```

**Copy the two contract addresses and the two transaction hashes now.** You need
them for STEP 18.

**On failure:** see **Troubleshooting**. The most common causes are an empty
account, a rate-limited RPC endpoint, and a stuck nonce.

---

## STEP 12 — Confirm the deployment on Etherscan

**Where:** your browser.

Open the two `explorer` URLs the migration printed, or go to
<https://sepolia.etherscan.io> and paste a contract address into the search box.

**Expected result:** a contract page showing a creation transaction, a balance
of 0 ETH, and a **Contract** tab. The creation transaction should read
**Success**.

This page is your evidence that the contracts are on a public Ethereum testnet.
Screenshot it for your report.

**If Etherscan says "not found":** wait 30 seconds and refresh — the indexer
lags the chain slightly. If it persists, confirm you are on
`sepolia.etherscan.io` and not `etherscan.io`.

---

## STEP 13 — Run the Sepolia smoke suite

**Where:** PowerShell.

```powershell
cd "C:\Users\durga\OneDrive\Documents\Block  chain AI ONDC\blockchain"
npx truffle test test\sepolia_smoke.test.js --network sepolia
```

**What it does:** sends about 8 real transactions against the deployed contracts
— registering a seller, recording a transaction, updating a trust score,
recording a fraud event, funding and releasing an escrow order, and raising and
resolving a dispute. It times every write and asserts each confirms in under
30 seconds (KPI 4).

**Why this file and not the whole suite:** the 51 tests in
`trust_registry.test.js` and `marketplace_escrow.test.js` deploy fresh contracts
in `beforeEach`. On Sepolia that would mean ~51 deployments — hours of waiting
and far more ether than a faucet will give you. Those 51 tests prove the
contract logic and they run on Ganache; this suite proves the deployment.

**How long:** 2–5 minutes.

**Expected output:**

```
      chain id        11155111
      TrustRegistry   0x5A2b...
      Escrow          0xC4d9...
      balance         0.0198 ETH

      registerSeller               14.21 s   block 4821998  gas 119844
      recordTransaction            12.88 s   block 4822000  gas 152203
      ...

      ---- KPI 4 (measured during this smoke run) ----
      min 11.9s  mean 13.4s  max 16.2s   all under 30s: true
      written to blockchain/build/sepolia-smoke-timings.json

  8 passing (3m)
```

**Keep `blockchain\build\sepolia-smoke-timings.json`.** (Run against the local
chain the same suite writes `local-smoke-timings.json` instead, so the filename
always names the network it measured.) It is the measured
evidence for KPI 4 — real numbers from a real network, which is exactly what the
assignment asks for.

**On failure:** if a test fails for lack of funds, top up at a faucet and
re-run. Re-running is safe; the suite uses a fresh order reference each time.

---

## STEP 14 — Start the backend against Sepolia

**Where:** PowerShell. Leave this window running.

```powershell
cd "C:\Users\durga\OneDrive\Documents\Block  chain AI ONDC"
python -m uvicorn main:app --reload --port 8000 --app-dir backend
```

**What it does:** starts the API. On boot it reads
`blockchain\build\contracts\*.json`, finds the entry for chain id `11155111`,
and connects to Sepolia using `SEPOLIA_RPC_URL`. **No address needs to be copied
anywhere** — discovery is automatic, and on Sepolia the lookup is strict, so a
leftover Ganache address can never be picked up by mistake.

**Expected output:**

```
INFO:     Uvicorn running on http://127.0.0.1:8000
INFO:     Application startup complete.
```

**On failure:** if you see `Could not import module`, you are missing
`--app-dir backend`. If you see a missing-package error, re-run STEP 7's `pip
install`.

---

## STEP 15 — Confirm the backend sees Sepolia

**Where:** a **second** PowerShell window (leave the server running in the
first).

```powershell
Invoke-RestMethod http://127.0.0.1:8000/api/blockchain/status | ConvertTo-Json
```

**Expected output:**

```json
{
  "connected": true,
  "network": "sepolia",
  "chain_id": 11155111,
  "trust_registry_address": "0x5A2b...",
  "escrow_address": "0xC4d9...",
  "explorer_trust_registry": "https://sepolia.etherscan.io/address/0x5A2b...",
  "backend_signer": "0x3f2a...",
  "can_write": true,
  "signer_error": null,
  "message": "Connected"
}
```

Three things to check:

- `chain_id` is **11155111**, not 1337.
- The addresses match what STEP 11 printed.
- `can_write` is **true**. If it is `false`, read `signer_error` — it says
  exactly what is wrong, usually a missing or mismatched
  `BACKEND_SIGNER_PRIVATE_KEY`.

**If `connected` is false:** the `message` field explains why. Stop the server,
fix `.env`, and restart.

---

## STEP 16 — Seed the demo data

**Where:** the second PowerShell window.

```powershell
cd "C:\Users\durga\OneDrive\Documents\Block  chain AI ONDC\backend"
python scripts\seed.py --reset
```

**What it does:** rebuilds the database with demo buyers, sellers, products and
interaction history so the marketplace has something to show.

**Expected output:** a summary ending with counts of users, sellers, products
and interactions created, and the demo login credentials.

**On failure:** if you get `database is locked` or `readonly database`, stop the
backend (Ctrl-C in the first window), re-run the seed, then start the backend
again.

---

## STEP 17 — Complete one purchase through MetaMask on Sepolia

**Where:** your browser.

1. Open <http://127.0.0.1:8000>.
2. Log in as the demo buyer (the credentials are printed by STEP 16).
3. Click **Connect Wallet**. MetaMask opens — approve the connection.
4. If MetaMask is not on Sepolia, the page offers to switch it. Approve.
5. Pick a product, place an order.
6. The page shows an escrow payment panel with the amount in SepoliaETH.
   Click to pay. MetaMask opens with the transaction — check that the **To**
   address is your `MarketplaceEscrow` address, then **Confirm**.
7. Wait for confirmation (~15 seconds).

**Expected result:** the order page shows a real transaction hash and a link to
Sepolia Etherscan. Following that link shows a **Success** transaction whose
`To` is the escrow contract.

**Copy that transaction hash.** It is the single best piece of evidence in your
whole report: a real buyer-signed payment, on a public Ethereum testnet,
verifiable by anyone.

**If MetaMask says "insufficient funds":** top up at a faucet. Each demo
purchase costs about 0.0002 ETH plus gas.

**If the payment panel says the seller has no wallet:** log in as the seller
account and set a wallet address in the seller profile first. Any valid address
works for the demo.

---

## STEP 18 — Record the real results in the documentation

**Where:** Notepad or VS Code.

This step is the one that matters for your submission. Open `docs\kpi-results.md`
and `docs\test-results.md` and replace the Sepolia placeholders with what you
actually observed.

You should now have all of these:

| Evidence | Where you got it |
|---|---|
| TrustRegistry address | STEP 11 output |
| MarketplaceEscrow address | STEP 11 output |
| Two deployment transaction hashes | STEP 11 output |
| Deployment gas used and cost | STEP 11 output |
| Etherscan contract pages | STEP 12 |
| Measured write timings (min/mean/max) | `blockchain\build\sepolia-smoke-timings.json` |
| Smoke suite pass count | STEP 13 output |
| MetaMask purchase transaction hash | STEP 17 |

Also change the status block at the top of this file and in
`docs\requirements-checklist.md` from:

```
SEPOLIA DEPLOYMENT   : NOT YET PERFORMED
SEPOLIA TESTING      : NOT YET PERFORMED
```

to `PERFORMED`, with the date.

**Write down only what you measured.** If a number came from Ganache, label it
Ganache. If it came from Sepolia, label it Sepolia. An honest "measured on
Ganache; Sepolia figures pending" is worth far more in a viva than a figure you
cannot defend.

**Do not put in your report:** your private key, your full RPC URL, or your
MetaMask password. The contract addresses and transaction hashes are public and
belong in the report.

---

## Troubleshooting

### 1. `insufficient funds for gas * price + value`

Your account does not have enough Sepolia ETH.

```powershell
cd "C:\Users\durga\OneDrive\Documents\Block  chain AI ONDC\backend"
python scripts\preflight_sepolia.py
```

The preflight prints the balance. Deployment needs ~0.03 ETH and the smoke suite
~0.01. Go back to **STEP 4** and use a different faucet. Check in MetaMask that
the balance actually arrived on **Sepolia**, not another network.

### 2. `Error: Invalid JSON RPC response` / `could not connect`

The RPC endpoint is unreachable or wrong.

- Confirm `SEPOLIA_RPC_URL` in `.env` starts with `https://` and has no quotes,
  trailing spaces, or leftover `<` `>` brackets.
- Confirm your Infura/Alchemy key is still active on their dashboard.
- Test it without revealing the key:

  ```powershell
  cd "C:\Users\durga\OneDrive\Documents\Block  chain AI ONDC\backend"
  python scripts\preflight_sepolia.py
  ```

  It reports the chain id it got back. If it is not 11155111, you have a
  mainnet or wrong-network endpoint — get a **Sepolia** URL.
- If you are on a college or office network, a firewall may be blocking it. Try
  a phone hotspot.

### 3. The migration hangs after "Saving artifacts", or never exits

This project's `truffle-config.js` sets `disableConfirmationListener: true` and
reuses a single provider, which is the usual fix. If it still hangs for more
than 5 minutes **after** printing the deployment summary, the deployment itself
succeeded — check Etherscan (**STEP 12**), press Ctrl-C, and confirm with:

```powershell
cd "C:\Users\durga\OneDrive\Documents\Block  chain AI ONDC\blockchain"
Get-Content build\deployment-sepolia.json
```

If that file has your addresses, you are deployed. Carry on to STEP 12.

### 4. `nonce too low` / `replacement transaction underpriced`

A previous transaction from this account is stuck or was counted twice.

1. Open MetaMask → Settings → Advanced → **Clear activity tab data**. This
   resets MetaMask's nonce tracking; it does not touch your funds.
2. Wait 2 minutes for any pending transaction to clear.
3. Re-run the migration with `--reset`:

   ```powershell
   cd "C:\Users\durga\OneDrive\Documents\Block  chain AI ONDC\blockchain"
   npx truffle migrate --network sepolia --reset
   ```

The backend already reads its nonce with the `"pending"` tag, so it will not
collide with a transaction still in the mempool.

### 5. A transaction stays pending forever

The gas price you offered is below what miners are currently accepting.

Add a higher price to `.env` and retry:

```ini
SEPOLIA_GAS_PRICE_GWEI=30
```

Check the current Sepolia gas price on Etherscan first. Raise it to 50 if 30 is
not enough. Remove the line again afterwards so the node quotes the price
normally.

### 6. MetaMask is on the wrong network

The app detects this and offers to switch. If the prompt does not appear:

- MetaMask → network dropdown → **Sepolia**.
- If Sepolia is missing: Settings → Advanced → **Show test networks** → on.
- Reload the page and click **Connect Wallet** again.
- If MetaMask offers to *add* the network, the correct values are: chain id
  `11155111`, currency `SepoliaETH`, RPC your own endpoint, explorer
  `https://sepolia.etherscan.io`.

### 7. The backend shows the wrong contract addresses

You are almost certainly still pointed at Ganache.

Check `.env` has `BLOCKCHAIN_NETWORK=sepolia`, then **restart the backend** —
the setting is read at startup. Confirm with STEP 15; `chain_id` must be
11155111.

On Sepolia the backend demands an exact chain-id match in the build artifacts,
so it will report "not connected" rather than silently use a Ganache address. If
it reports that, your contracts are not deployed to Sepolia yet — go back to
STEP 11.

### 8. `can_write` is false, or trust scores never update

The backend can read Sepolia but cannot sign. Read the `signer_error` field in
STEP 15's output; it names the problem.

- `BACKEND_SIGNER_PRIVATE_KEY is not set` → add it to `.env` (same value as
  `DEPLOYER_PRIVATE_KEY`) and restart the backend.
- `BACKEND_SIGNER_ADDRESS does not match` → the address and the key refer to
  different accounts. Clear `BACKEND_SIGNER_ADDRESS` (leave it blank) and
  restart.
- If you deliberately used two different accounts, the signer account also needs
  Sepolia ETH, and the contracts must have been deployed **with**
  `BACKEND_SIGNER_ADDRESS` set — otherwise re-run the migration with `--reset`.

### 9. `Error: Cannot find module '@truffle/hdwallet-provider'`

Dependencies are not installed in the right folder.

```powershell
cd "C:\Users\durga\OneDrive\Documents\Block  chain AI ONDC\blockchain"
npm install
```

It must be run in `blockchain\`, not in the project root.

### 10. PowerShell: `running scripts is disabled on this system`

Your execution policy blocks the `.ps1` file. Either allow it for this window
only:

```powershell
Set-ExecutionPolicy -Scope Process -ExecutionPolicy Bypass
.\deploy-sepolia.ps1
```

or use the batch wrapper, which does the same thing for one process:

```powershell
.\deploy-sepolia.bat
```

Neither changes any permanent setting.

### 11. The smoke suite fails with `has no method 'deployed'` or `not deployed`

The test is looking for contracts on Sepolia that are not there.

- Confirm `blockchain\build\deployment-sepolia.json` exists and holds addresses.
- Confirm you passed `--network sepolia` — without it, Truffle looks at Ganache.
- If the build folder was deleted after deployment, the addresses are gone; the
  contracts are still on chain but Truffle cannot find them. Re-run the
  migration with `--reset` (it costs gas again) or restore the build folder.

### 12. Rate limited: `429 Too Many Requests` / `exceeded quota`

Free RPC tiers throttle hard. The config already polls every 15 seconds to stay
inside the quota. If you still hit it:

- Wait 10 minutes and retry — most quotas are per-hour.
- Create a second free key with the other provider and swap
  `SEPOLIA_RPC_URL`.
- Run `deploy-sepolia.ps1 -SkipTests` first, then run the smoke suite separately
  a few minutes later.

---

## What is already verified, and what this guide adds

| | Ganache (done) | Sepolia (this guide) |
|---|---|---|
| Contract logic, 51 tests | ✅ passing | proven locally, not re-run |
| Sepolia smoke suite, 8 tests | ✅ passing on Ganache | STEP 13 |
| Backend + ML + API, 92 tests | ✅ passing | unchanged by network |
| End-to-end flow, 44 checks | ✅ passing | STEP 17 does the buyer path live |
| Public block explorer evidence | not applicable | STEP 12, STEP 17 |
| KPI 4 write timings | measured locally (mean 0.05 s) | STEP 13 measures them for real |

The Ganache figures are real measurements of a real EVM; they are simply not
measurements of a public network. That distinction is the whole point of
performing STEP 11 through STEP 13, and it is the distinction to draw in your
report.
