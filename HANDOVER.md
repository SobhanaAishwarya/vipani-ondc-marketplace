# Vipani — Blockchain-AI Enhanced ONDC Implementation

An ONDC-inspired marketplace combining an open product catalogue, machine learning
on order risk, decentralised seller trust scoring, and payment held in escrow on the
Ethereum Sepolia test network.

**Live deployment:** https://vipani-t4dc.onrender.com
(free hosting — the first page load takes 30-50 seconds while the server wakes)

**Source:** https://github.com/durgavelamala/vipani

---

## Running it locally

```
python -m venv .venv
.venv\Scripts\activate                 # Windows
pip install -r requirements.txt
copy .env.example .env                 # then fill in the values you need
python -m uvicorn main:app --port 8000 --app-dir backend
```

Open http://localhost:8000

### Demo accounts

| Role | Email | Password |
|---|---|---|
| Buyer | buyer1@ondcdemo.in | Demo@1234 |
| Seller | seller1@ondcdemo.in | Demo@1234 |
| Administrator | admin@ondcdemo.in | Demo@1234 |

The seeded catalogue (`backend/ondc.db`, 5,614 listings from 62 sellers) is included,
so the application works immediately without any data import.

---

## What is deliberately NOT in this archive

| Not included | Why | How to obtain it |
|---|---|---|
| `.env` | Holds live private keys and an RPC key. Never distributed. | Copy `.env.example` and fill it in. |
| `ml/models/order_risk_model.joblib` (92 MB) | Too large to distribute. | Run `ml/fraud_detection/train_order_risk.py`. Without it the fraud service falls back to its documented rule-based score and the application runs normally. |
| `ml/datasets/` (98 MB) | Published datasets, not ours to redistribute. | `ml/fraud_detection/download_dataset.py` fetches each from its published URL and verifies the checksum. |
| `node_modules/` | Reinstallable. | `npm install` |

## Verifying the blockchain claims independently

The deployed contracts on Ethereum Sepolia (chain 11155111):

- MarketplaceEscrow `0xD62b93B5C0552dB5AFD00ED9dd280BC82804e052`
- TrustRegistry `0xeb3812Ea7679e238d61A25C6d4ed4aA74176dbc7`

Every transaction hash shown anywhere in the application can be pasted into
`sepolia.etherscan.io` and checked without this code, this database, or this server.

## Data provenance

`/data-sources.html` is public and needs no sign-in. It lists every dataset the
catalogue was built from with its publisher, its licence, the SHA-256 checksum of the
exact file that was read, and how many of its rows were loaded.

Product photographs come from Amazon Berkeley Objects (CC BY 4.0).

> This system is not connected to the production ONDC network. See `docs/ondc-context.md`.
