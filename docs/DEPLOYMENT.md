# Deployment

```
LOCAL (Ganache)  : deployed, tested, in use
SEPOLIA          : prepared and configured — NOT DEPLOYED
```

Nothing in this repository claims a Sepolia deployment that has not happened.
`docs/SEPOLIA-DEPLOYMENT-WINDOWS.md` is the step-by-step procedure for
performing it; this document is the shape of it.

---

## 1. Local development chain

```bash
# 1. a chain
npx ganache --chain.chainId 1337 --chain.networkId 1337 --wallet.deterministic

# 2. the contracts
cd blockchain && npx truffle migrate --network development

# 3. the data
python backend/scripts/seed.py --reset

# 4. the application
cd backend && python -m uvicorn main:app --reload
```

Then open `http://127.0.0.1:8000`. Addresses are written to
`blockchain/build/deployment.json` and read from the build artefacts by the
backend, so **no contract address is ever copied into `.env` by hand** — a
redeploy is picked up automatically.

Demo sign-ins are printed by the seed script. The password is `Demo@1234` and
every one of those accounts is labelled as a demo account throughout the
interface.

---

## 2. Configuration

Everything comes from environment variables. `.env.example` documents each one
with a placeholder; `.env` is git-ignored and must stay that way.

| Variable | Purpose |
|---|---|
| `APP_ENV` | `development` or `production`. In production the application refuses to start on the default JWT secret |
| `JWT_SECRET` | signing key for access tokens |
| `DATABASE_URL` | SQLite by default; any SQLAlchemy URL works |
| `BLOCKCHAIN_NETWORK` | `ganache` or `sepolia` |
| `GANACHE_RPC_URL` | local node |
| `SEPOLIA_RPC_URL` | an RPC endpoint, which usually carries an API key |
| `DEPLOYER_MNEMONIC` *or* `DEPLOYER_PRIVATE_KEY` | used by Truffle for a Sepolia migration |
| `CHAIN_ORACLE_PRIVATE_KEY` | the key the backend uses for trust writes |
| `FRAUD_HIGH_RISK_THRESHOLD`, `FRAUD_MEDIUM_RISK_THRESHOLD` | override the model's own operating point |

**No key, password or RPC secret is in source.** No script prints a private key,
and no part of this system can ask for one.

---

## 3. Sepolia — what is ready and what remains

**Ready:**

- `truffle-config.js` has a `sepolia` network reading an RPC URL and a
  deployer credential from the environment, with a clear error if either is
  missing
- `backend/scripts/preflight_sepolia.py` checks the configuration, the balance
  and the connection before anything is spent
- `deploy-sepolia.ps1` and `deploy-sepolia.bat` wrap the migration for Windows
- `blockchain/test/sepolia_smoke.test.js` — 8 tests that exercise the contracts
  against a public-testnet configuration, so the deployment has a check waiting
  for it
- the backend switches network purely on `BLOCKCHAIN_NETWORK`, and renders
  Etherscan links automatically once it is on a public chain

**Remaining:**

1. Create a **brand-new** MetaMask account for this. Never one that has held
   real ether.
2. Fund it from a Sepolia faucet.
3. Put the RPC URL and the deployer credential in `.env`.
4. `python backend/scripts/preflight_sepolia.py`
5. `cd blockchain && npx truffle migrate --network sepolia`
6. `npx truffle test --network sepolia`
7. Set `BLOCKCHAIN_NETWORK=sepolia` and restart the backend.
8. Re-measure the confirmation-time KPI, which will change substantially — a
   local chain mines instantly, Sepolia adds roughly twelve seconds of block
   time to every transaction.

Until step 5 happens, every latency figure in this project is labelled as a
local measurement, both in the documentation and in the interface.

---

## 4. Running it for real

This is a prototype and is not written to be deployed publicly. If it were, the
minimum would be:

| | |
|---|---|
| TLS | terminated by a reverse proxy; the application speaks plain HTTP |
| Database | PostgreSQL rather than SQLite, with backups and encryption at rest |
| Secrets | a secret manager, with rotation — not a `.env` file |
| Rate limiting | shared state, not the in-process limiter, which resets on restart |
| Oracle key | a hardware or managed signer, not an environment variable |
| Arbiter | a multisig or a governance process, not a single key |
| Contracts | an independent audit before any real value touches them |

`docs/SECURITY.md` states the full list of what this setup does not provide.

---

## 5. Reproducing everything from scratch

```bash
git clone <repo> && cd blockchain-ai-ondc
npm install
pip install -r requirements.txt
cp .env.example .env                      # then fill it in

npx ganache --chain.chainId 1337 --wallet.deterministic &
cd blockchain && npx truffle migrate --network development && cd ..

python backend/scripts/seed.py --reset    # downloads, checksums and loads the datasets
python ml/fraud_detection/train_creditcard.py
python ml/fraud_detection/train_order_risk.py
python ml/recommendation/evaluate_ranking.py

cd backend && python -m pytest tests -q
cd ../blockchain && npx truffle test --network development
```

Every dataset is downloaded from its published URL, checksummed and
schema-validated on the way in. A pipeline that cannot reach its source fails
loudly rather than substituting anything.
