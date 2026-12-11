# Setup guide

## Prerequisites

| Requirement | Version | Check |
|---|---|---|
| Python | 3.10+ | `python --version` |
| Node.js | 18+ | `node --version` |
| npm | 9+ | `npm --version` |
| MetaMask | latest | browser extension |

## 1. Install dependencies

```bash
cd blockchain-ai-ondc

python -m pip install -r requirements.txt     # Python: FastAPI, SQLAlchemy, scikit-learn, web3 …
npm install                                   # Node: Truffle, Ganache, solc
```

On Linux/macOS you may prefer a virtual environment:

```bash
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
```

## 2. Environment

```bash
cp .env.example .env
```

The defaults work for local development with no edits. Fill in the Sepolia section only when
you want to deploy to the public testnet. **Never commit `.env`** — it is gitignored.

## 3. Start a local blockchain

In its own terminal, and leave it running:

```bash
npx ganache --chain.chainId 1337 --wallet.deterministic --server.port 8545
```

`--wallet.deterministic` gives the same ten pre-funded accounts every time, which makes
MetaMask setup repeatable.

## 4. Compile and deploy the contracts

```bash
cd blockchain
npx truffle compile
npx truffle migrate --network development --reset
cd ..
```

The deployed addresses are written into `blockchain/build/contracts/*.json`, which is where
the backend reads them from. Nothing needs to be copied by hand.

## 5. Train the models

```bash
python ml/fraud_detection/download_dataset.py            # ~98 MB, real ULB dataset
python ml/fraud_detection/train_creditcard.py            # 2–5 min (KPI 2 evidence)
python ml/fraud_detection/train_order_risk.py            # produces the served model
python ml/recommendation/evaluate_ranking.py             # KPI 3
```

The backend will start without these, but it falls back to a rule-based scorer and says so
in `GET /api/fraud/model-info`.

## 6. Seed the database

```bash
python backend/scripts/seed.py --reset
```

Downloads and checksums two public datasets, then loads 5,612 real listings and 61 real
seller participants with their observed delivery records, plus a small labelled demo layer:
four accounts and two TEST LISTING products. It creates no orders, no disputes and no
interaction
history. Every row is flagged `is_demo`.

## 7. Run

```bash
python backend/main.py
```

- Application: <http://localhost:8000>
- API docs: <http://localhost:8000/docs>

Demo accounts (password `Demo@1234` for all):
`buyer1@ondcdemo.in` · `seller1@ondcdemo.in` · `admin@ondcdemo.in`

## 8. MetaMask

1. Open MetaMask → **Networks → Add network manually**
   - Name: `Ganache Local`
   - RPC URL: `http://127.0.0.1:8545`
   - Chain ID: `1337`
   - Symbol: `ETH`
2. Import a test account: **Account menu → Import account**, and paste a private key from the
   Ganache terminal output.
   These keys are printed publicly by Ganache and control only worthless local test ether.
   **Never import a real key into a development setup.**
3. In the app, sign in and click **Connect MetaMask** on your dashboard.

## 9. Verify everything works

```bash
python -m pytest                                  # 82 backend + ML tests
cd blockchain && npx truffle test && cd ..        # 69 contract tests (Ganache)
python backend/scripts/e2e_demo.py                # 44 end-to-end checks
```

---

## PostgreSQL / MySQL

SQLite is the zero-setup default. For the final submission, point `DATABASE_URL` at a server
database:

```bash
# PostgreSQL
createdb ondc
DATABASE_URL=postgresql+psycopg2://ondc:ondc@localhost:5432/ondc

# MySQL
mysql -u root -e "CREATE DATABASE ondc CHARACTER SET utf8mb4;"
DATABASE_URL=mysql+pymysql://ondc:ondc@localhost:3306/ondc
```

Put the line in `.env`, then re-seed:

```bash
python backend/scripts/seed.py --reset
```

No code changes are needed — SQLAlchemy selects the dialect from the URL.

## Sepolia testnet

1. Get an RPC endpoint (Infura, Alchemy, or any public Sepolia RPC).
2. Create a **fresh** MetaMask account for this — never reuse one that holds real funds.
3. Fund it from a Sepolia faucet.
4. In `.env`:

```env
SEPOLIA_RPC_URL=https://sepolia.infura.io/v3/YOUR_PROJECT_ID
DEPLOYER_PRIVATE_KEY=0xyour_test_account_private_key
BLOCKCHAIN_NETWORK=sepolia
BACKEND_SIGNER_PRIVATE_KEY=0xyour_test_account_private_key
```

5. Deploy and measure:

```bash
cd blockchain
npx truffle migrate --network sepolia
npx truffle exec scripts/measure_performance.js --network sepolia
```

6. Restart the backend. Etherscan links appear automatically throughout the UI.

---

## Troubleshooting

**"Blockchain offline" in the UI**
Ganache is not running, or the contracts are not deployed on the chain the backend is
pointed at. Start Ganache, re-run `truffle migrate`, then restart the backend (or click
**Reconnect to node** on the admin blockchain page).

**`truffle compile` fails to download the Solidity compiler**
Already handled: `solc@0.8.37` is an npm devDependency (pinned exactly, so a later install cannot silently change the bytecode) and `truffle-config.js` resolves it
automatically. Just make sure `npm install` completed.

**`GET /api/fraud/model-info` says "rule-based fallback"**
Run `python ml/fraud_detection/train_order_risk.py`.

**MetaMask says "wrong network"**
The app offers to switch, and to add the Ganache network if MetaMask does not know it.
Accept the prompt.

**MetaMask nonce errors after restarting Ganache**
Ganache restarts reset the chain. In MetaMask: **Settings → Advanced → Clear activity tab
data**.

**"Seller has not linked a wallet address" at checkout**
The seller account needs a MetaMask wallet before it can receive escrow payments. Sign in as
that seller and connect one.

**Port 8000 already in use**
`uvicorn main:app --port 8080 --app-dir backend`, and add the new origin to `CORS_ORIGINS`.
