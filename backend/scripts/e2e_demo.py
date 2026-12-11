"""End-to-end demonstration of the complete system flow (assignment Section 35).

Exercises every step of the pipeline against the RUNNING backend and a REAL
Ethereum chain:

   register/login -> browse -> recommendations -> trust score -> place order
   -> AI fraud gate -> escrow payment signed with a private key exactly as
   MetaMask would sign it -> backend verifies the real receipt -> order
   confirmed -> trust score updated on chain -> dispute raised -> automated
   decision engine -> funds moved by the smart contract -> admin analytics

WHY A PRIVATE KEY HERE AND NOT IN THE APP
-----------------------------------------
In the browser the buyer signs with MetaMask and the server never sees a key.
This script is a HEADLESS stand-in for that browser step, so it has to sign
locally. It therefore CREATES BRAND-NEW throwaway keypairs at runtime: nothing
is hard-coded, nothing is reused between runs, and the keys control only
valueless test ether.

Funding those wallets differs by network. On Ganache they are funded from the
node's first unlocked account. On Sepolia there are no unlocked accounts, so
the funding transfer is signed with the key in BACKEND_SIGNER_PRIVATE_KEY (read
from .env, never printed). Set BLOCKCHAIN_NETWORK=sepolia and the script
switches automatically.

The backend treats the resulting transaction exactly as it treats a MetaMask
one - it re-fetches the receipt from the node and verifies it independently,
which is the property this script exists to prove.

Prerequisites (local)
---------------------
   1. ganache running          (npx ganache --chain.chainId 1337 --wallet.deterministic)
   2. contracts migrated       (cd blockchain && npx truffle migrate --network development)
   3. backend running          (python backend/main.py)
   4. database seeded          (python backend/scripts/seed.py --reset)

Prerequisites (Sepolia)
-----------------------
   1. .env has SEPOLIA_RPC_URL, BACKEND_SIGNER_PRIVATE_KEY, BLOCKCHAIN_NETWORK=sepolia
   2. contracts migrated       (cd blockchain && npx truffle migrate --network sepolia)
   3. the signing account holds ~0.05 Sepolia ETH
   4. backend restarted so it picks up the Sepolia config

Run:  python backend/scripts/e2e_demo.py
"""
from __future__ import annotations

import json
import os
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

from dotenv import load_dotenv

BACKEND_DIR = Path(__file__).resolve().parents[1]
ROOT_DIR = BACKEND_DIR.parent
sys.path.insert(0, str(BACKEND_DIR))
load_dotenv(ROOT_DIR / ".env")

from web3 import Web3  # noqa: E402

API = os.getenv("E2E_API", "http://127.0.0.1:8000")
PASSWORD = "Demo@1234"

# The RPC follows whatever the backend is configured for, so this script works
# unchanged on Ganache and on Sepolia.
NETWORK = os.getenv("BLOCKCHAIN_NETWORK", "ganache").lower()
RPC = (
    os.getenv("SEPOLIA_RPC_URL", "")
    if NETWORK == "sepolia"
    else os.getenv("GANACHE_RPC_URL", "http://127.0.0.1:8545")
)
# On a public testnet a transaction takes a block, not a millisecond.
CHAIN_TIMEOUT = 300 if NETWORK == "sepolia" else 180
FUND_ETH = 0.02 if NETWORK == "sepolia" else 5

PASS, FAIL = "  [PASS]", "  [FAIL]"
results: list[tuple[str, bool, str]] = []


def step(title: str) -> None:
    print(f"\n{'-' * 76}\n {title}\n{'-' * 76}")


def check(label: str, condition: bool, detail: str = "") -> bool:
    results.append((label, bool(condition), detail))
    print(f"{PASS if condition else FAIL} {label}" + (f"  ->  {detail}" if detail else ""))
    return bool(condition)


def api(method: str, path: str, data=None, token=None, timeout=180):
    req = urllib.request.Request(API + path, method=method)
    req.add_header("Content-Type", "application/json")
    if token:
        req.add_header("Authorization", f"Bearer {token}")
    body = json.dumps(data).encode() if data is not None else None
    try:
        with urllib.request.urlopen(req, body, timeout=timeout) as response:
            text = response.read().decode()
            return response.status, (json.loads(text) if text else None)
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read().decode()[:500]


def main() -> int:
    print("=" * 76)
    print("  END-TO-END DEMONSTRATION - Blockchain-AI Enhanced ONDC")
    print("=" * 76)

    w3 = Web3(Web3.HTTPProvider(RPC))
    if not RPC:
        print("No RPC URL configured. Set SEPOLIA_RPC_URL (or GANACHE_RPC_URL) in .env")
        return 1
    if not w3.is_connected():
        print(f"Cannot reach the {NETWORK} node at {RPC}")
        return 1
    print(f"  network        : {NETWORK} (chain id {w3.eth.chain_id})")

    # Fresh throwaway wallets per run. Using new addresses every time keeps the
    # script repeatable: a wallet address can only be linked to one marketplace
    # account, so reusing fixed addresses would fail on the second run.
    buyer_account = w3.eth.account.create()
    seller_account = w3.eth.account.create()

    # Funding them differs by network, and this is the part that silently broke
    # on Sepolia before: a public testnet has NO unlocked accounts, so
    # eth_sendTransaction from a node account cannot work there.
    funder_key = (
        os.getenv("BACKEND_SIGNER_PRIVATE_KEY") or os.getenv("DEPLOYER_PRIVATE_KEY") or ""
    ).strip()

    if NETWORK == "sepolia":
        if not funder_key:
            print(
                "\n  Sepolia run needs a funding key.\n"
                "  Set BACKEND_SIGNER_PRIVATE_KEY (or DEPLOYER_PRIVATE_KEY) in .env to the\n"
                "  faucet-funded test account, so this script can seed the two throwaway\n"
                "  wallets it creates. The key is read from .env and never printed."
            )
            return 1
        funder = w3.eth.account.from_key(
            funder_key if funder_key.startswith("0x") else "0x" + funder_key
        )
        balance = w3.from_wei(w3.eth.get_balance(funder.address), "ether")
        print(f"  funding account: {funder.address}  ({balance:.4f} ETH)")
        needed = FUND_ETH * 2 + 0.005
        if float(balance) < needed:
            print(
                f"\n  Not enough Sepolia ETH: need about {needed:.3f}, have {balance:.4f}.\n"
                "  Top up from a faucet and re-run."
            )
            return 1

    for label, account in (("buyer", buyer_account), ("seller", seller_account)):
        if NETWORK == "sepolia":
            tx = {
                "from": funder.address,
                "to": account.address,
                "value": w3.to_wei(FUND_ETH, "ether"),
                "nonce": w3.eth.get_transaction_count(funder.address),
                "gas": 21000,
                "gasPrice": w3.eth.gas_price,
                "chainId": w3.eth.chain_id,
            }
            signed = w3.eth.account.sign_transaction(tx, funder.key)
            raw = getattr(signed, "raw_transaction", None) or signed.rawTransaction
            tx_hash = w3.eth.send_raw_transaction(raw)
        else:
            tx_hash = w3.eth.send_transaction({
                "from": w3.eth.accounts[0],
                "to": account.address,
                "value": w3.to_wei(FUND_ETH, "ether"),
            })
        w3.eth.wait_for_transaction_receipt(tx_hash, timeout=CHAIN_TIMEOUT)
        print(f"  {label} wallet  : {account.address}  (funded with {FUND_ETH} test ETH)")

    # ---------------------------------------------------------------- 1. auth
    step("1. Authentication and role-based access")
    status, admin = api("POST", "/api/auth/login",
                        {"email": "admin@ondcdemo.in", "password": PASSWORD})
    if not check("admin logs in", status == 200, f"HTTP {status}"):
        return 1
    admin_token = admin["access_token"]

    suffix = int(time.time())
    status, buyer = api("POST", "/api/auth/register", {
        "name": "E2E Demo Buyer", "email": f"e2e.buyer.{suffix}@ondcdemo.in",
        "password": PASSWORD, "role": "BUYER",
    })
    check("buyer registers", status == 201, f"HTTP {status}")
    buyer_token = buyer["access_token"]
    buyer_id = buyer["user"]["id"]

    status, seller_reg = api("POST", "/api/auth/register", {
        "name": "E2E Demo Seller", "email": f"e2e.seller.{suffix}@ondcdemo.in",
        "password": PASSWORD, "role": "SELLER",
        "business_name": f"E2E Demo Electronics {suffix}", "category": "Electronics",
    })
    check("seller registers", status == 201, f"HTTP {status}")
    seller_token = seller_reg["access_token"]
    seller_id = seller_reg["seller_id"]

    status, _ = api("GET", "/api/analytics/overview", token=buyer_token)
    check("buyer is denied the admin analytics endpoint", status == 403, f"HTTP {status}")

    # ------------------------------------------------------------- 2. wallets
    step("2. Linking MetaMask wallet addresses (ownership proved by signature)")

    def link_wallet(label, token, account):
        """Request a challenge, sign it with the wallet key, submit the proof."""
        from eth_account.messages import encode_defunct

        status, challenge = api("POST", "/api/auth/wallet/challenge", {}, token=token)
        if not check(f"{label} receives a signing challenge", status == 200, f"HTTP {status}"):
            return False
        signature = account.sign_message(
            encode_defunct(text=challenge["message"])
        ).signature.hex()
        signature = signature if signature.startswith("0x") else "0x" + signature
        status, response = api(
            "PUT",
            "/api/auth/wallet",
            {"wallet_address": account.address, "signature": signature},
            token=token,
        )
        if not check(f"{label} links wallet with a valid signature", status == 200,
                     account.address):
            print(response)
            return False
        return True

    if not link_wallet("buyer", buyer_token, buyer_account):
        return 1
    if not link_wallet("seller", seller_token, seller_account):
        return 1

    # The same address cannot be claimed without the key that controls it.
    from eth_account.messages import encode_defunct

    status, challenge = api("POST", "/api/auth/wallet/challenge", {}, token=buyer_token)
    forged = seller_account.sign_message(
        encode_defunct(text=challenge["message"])
    ).signature.hex()
    forged = forged if forged.startswith("0x") else "0x" + forged
    status, _ = api(
        "PUT",
        "/api/auth/wallet",
        {"wallet_address": buyer_account.address, "signature": forged},
        token=buyer_token,
    )
    check("a signature from the wrong wallet is rejected", status == 401, f"HTTP {status}")

    status, trust = api("GET", f"/api/trust/seller/{seller_id}")
    check("seller registered on the TrustRegistry contract",
          status == 200 and trust.get("onchain_score") is not None,
          f"on-chain score = {trust.get('onchain_score')}")

    # ------------------------------------------------------------ 3. products
    step("3. Seller lists a product")
    status, product = api("POST", "/api/products", {
        "name": "E2E Demo Wireless Earbuds",
        "description": "Demo product created by the end-to-end test. Electronics category.",
        "category": "Electronics", "price": 2499.0, "stock": 25,
    }, token=seller_token)
    check("product created", status == 201, f"id={product.get('id') if status == 201 else product}")
    product_id = product["id"]

    status, listing = api("GET", "/api/products?q=E2E%20Demo%20Wireless")
    check("product is searchable", status == 200 and listing["total"] >= 1,
          f"{listing.get('total')} match(es)")

    # ----------------------------------------------------- 4. recommendations
    step("4. Recommendations and buyer-seller matching")
    for pid in [p["id"] for p in listing["items"][:1]] + [product_id]:
        api("GET", f"/api/products/{pid}", token=buyer_token)

    status, recs = api("GET", f"/api/recommendations/{buyer_id}?top_n=5", token=buyer_token)
    check("recommendations returned", status == 200 and len(recs["items"]) > 0,
          f"strategy={recs.get('strategy')}, {len(recs.get('items', []))} items")
    if status == 200 and recs["items"]:
        top = recs["items"][0]
        check("every recommendation carries a score and a human-readable reason",
              top["matching_score"] > 0 and len(top["reason"]) > 10,
              f"{top['product_name'][:30]} | {top['matching_score']} | {top['reason'][:45]}")

    # ------------------------------------------------------- 5. trust display
    step("5. Seller trust score (database + on-chain)")
    status, trust = api("GET", f"/api/trust/seller/{seller_id}")
    check("trust score available with a full breakdown",
          status == 200 and "breakdown" in trust,
          f"score={trust['score']}, on-chain={trust['onchain_score']}, "
          f"verified={trust['onchain_verified']}")

    # -------------------------------------------------- 6. AI risk gate
    step("6. AI risk gate - extreme-risk orders must be flagged")

    status, high_risk = api("POST", "/api/fraud/predict", {
        "order_value": 250000,
        "avg_item_price": 250000,
        "item_count": 1,
        "hour_of_day": 3,
        "day_of_week": 6,
        "seller_prior_orders": 0,
        "seller_prior_failure_rate": 0.9,
        "category_prior_failure_rate": 0.4,
        "category_mean_price": 400,
        "buyer_prior_orders": 0,
    }, token=buyer_token)

    check(
        "risk model flags an extreme-risk order for review or hold",
        status == 200 and high_risk["risk_level"] in {"MEDIUM", "HIGH"},
        f"p={high_risk.get('risk_probability')}, "
        f"risk={high_risk.get('risk_level')}, "
        f"decision={high_risk.get('decision')}"
    )

    status, low_risk = api("POST", "/api/fraud/predict", {
        "order_value": 799,
        "avg_item_price": 799,
        "item_count": 1,
        "hour_of_day": 15,
        "day_of_week": 2,
        "seller_prior_orders": 1200,
        "seller_prior_failure_rate": 0.004,
        "category_prior_failure_rate": 0.01,
        "category_mean_price": 750,
        "buyer_prior_orders": 40,
    }, token=buyer_token)

    check(
        "risk model passes an ordinary order as LOW",
        status == 200 and low_risk["risk_level"] == "LOW",
        f"p={low_risk.get('risk_probability')}"
    )

    status, _ = api(
        "POST",
        "/api/fraud/predict",
        {"order_value": 500, "avg_item_price": 500}
    )

    check(
        "the risk model is not an open oracle (401 without a token)",
        status == 401,
        f"HTTP {status}"
    )

    # ------------------------------------------------------- 7. order + gate
    step("7. Buyer places an order - the fraud gate runs automatically")
    status, order_response = api("POST", "/api/orders", {
        "product_id": product_id, "quantity": 1, "shipping_city": "Bengaluru",
    }, token=buyer_token)
    if not check("order created", status == 201, f"HTTP {status}"):
        print(order_response)
        return 1

    order = order_response["order"]
    order_id = order["id"]
    fraud = order_response["fraud"]
    check("order was scored by the AI model before payment",
          fraud["risk_probability"] is not None,
          f"p={fraud['risk_probability']:.4f}, risk={fraud['risk_level']}, "
          f"model={fraud['model_version']}")
    check("approved order is AWAITING_PAYMENT, not yet paid",
          order_response["approved"] and order["status"] == "AWAITING_PAYMENT",
          order["status"])
    check("order carries no blockchain hash before payment",
          order["blockchain_tx_hash"] is None)

    escrow_info = order_response["escrow"]
    if not check("escrow handoff data is ready for MetaMask",
                 escrow_info and escrow_info["ready"],
                 f"escrow={escrow_info.get('escrow_address') if escrow_info else None}, "
                 f"{escrow_info.get('amount_eth') if escrow_info else ''} ETH"):
        print(escrow_info)
        return 1

    # -------------------------------------------- 8. escrow payment (MetaMask)
    step("8. Escrow payment - signed locally exactly as MetaMask would sign it")
    artifact = json.loads(
        (ROOT_DIR / "blockchain" / "build" / "contracts" / "MarketplaceEscrow.json")
        .read_text(encoding="utf-8")
    )
    escrow = w3.eth.contract(
        address=Web3.to_checksum_address(escrow_info["escrow_address"]), abi=artifact["abi"]
    )

    order_ref = bytes.fromhex(escrow_info["order_reference"].removeprefix("0x"))
    value_wei = int(escrow_info["amount_wei"])

    started = time.perf_counter()
    tx = escrow.functions.createOrder(
        Web3.to_checksum_address(escrow_info["seller_wallet"]), order_ref
    ).build_transaction({
        "from": buyer_account.address,
        "value": value_wei,
        "nonce": w3.eth.get_transaction_count(buyer_account.address),
        "gas": 400_000,
        "gasPrice": w3.eth.gas_price,
        "chainId": escrow_info["chain_id"],
    })
    signed = w3.eth.account.sign_transaction(tx, buyer_account.key)
    raw = getattr(signed, "raw_transaction", None) or signed.rawTransaction
    tx_hash = w3.eth.send_raw_transaction(raw)
    receipt = w3.eth.wait_for_transaction_receipt(tx_hash, timeout=CHAIN_TIMEOUT)
    submit_to_receipt = time.perf_counter() - started

    check("escrow payment mined successfully", receipt.status == 1,
          f"block {receipt.blockNumber}, gas {receipt.gasUsed}")
    check("payment confirmed in under 30 seconds (KPI 4)", submit_to_receipt < 30,
          f"{submit_to_receipt:.3f} s on {NETWORK}")

    contract_balance = w3.eth.get_balance(escrow.address)
    check("funds are held by the escrow contract, not the seller",
          contract_balance >= value_wei, f"{w3.from_wei(contract_balance, 'ether')} ETH locked")

    tx_hash_hex = tx_hash.hex() if not isinstance(tx_hash, str) else tx_hash
    if not tx_hash_hex.startswith("0x"):
        tx_hash_hex = "0x" + tx_hash_hex

    # ---------------------------------------------- 9. backend verification
    step("9. Backend independently verifies the transaction on chain")
    status, verified = api("POST", "/api/blockchain/record-transaction",
                           {"order_id": order_id, "tx_hash": tx_hash_hex}, token=buyer_token)
    if not check("backend accepted the verified transaction", status == 200, f"HTTP {status}"):
        print(verified)
        return 1

    check("transaction hash recorded", verified["tx_hash"] == tx_hash_hex, verified["tx_hash"])
    check("block number recorded", verified["block_number"] is not None,
          f"block {verified['block_number']}")
    check("network recorded", bool(verified["network"]),
          f"{verified['network']} (chain id {verified['chain_id']})")
    check("backend-measured processing time is under 30 s (KPI 4)",
          verified["processing_seconds"] is not None and verified["processing_seconds"] < 30,
          f"{verified['processing_seconds']} s")

    status, order_now = api("GET", f"/api/orders/{order_id}", token=buyer_token)
    check("order is now CONFIRMED", order_now["status"] == "CONFIRMED", order_now["status"])

    # A forged hash must be rejected - this proves hashes are never fabricated.
    status, _ = api("POST", "/api/blockchain/record-transaction",
                    {"order_id": order_id, "tx_hash": "0x" + "ab" * 32}, token=buyer_token)
    check("a fabricated transaction hash is rejected", status in (400, 404, 409),
          f"HTTP {status}")

    # ------------------------------------------------- 10. fulfilment + trust
    step("10. Seller fulfils the order; trust score is recomputed and re-published")
    status, trust_before = api("GET", f"/api/trust/seller/{seller_id}")
    before_score = trust_before["score"]

    status, _ = api("POST", f"/api/orders/{order_id}/status?new_status=SHIPPED", token=seller_token)
    check("seller marks the order SHIPPED", status == 200, f"HTTP {status}")

    status, _ = api("POST", f"/api/orders/{order_id}/status?new_status=DELIVERED", token=buyer_token)
    check("buyer marks the order DELIVERED", status == 200, f"HTTP {status}")

    status, trust_after = api("GET", f"/api/trust/seller/{seller_id}")
    check("trust score changed after a successful transaction",
          trust_after["score"] != before_score,
          f"{before_score} -> {trust_after['score']}")
    check("trust score is mirrored on chain",
          trust_after["onchain_score"] is not None,
          f"on-chain {trust_after['onchain_score']}, verified={trust_after['onchain_verified']}")

    # --------------------------------------------------------- 11. dispute
    step("11. Dispute -> automated decision engine -> smart contract executes")
    escrow_order_id = order_now["escrow_order_id"]
    check("escrow order id was decoded from the receipt event",
          escrow_order_id is not None, f"escrow order #{escrow_order_id}")

    evidence = (
        "Tracking shows delivered but the parcel never arrived. I have the courier "
        "tracking screenshot and the building CCTV photo from that afternoon, plus "
        "the invoice and the delivery email."
    )
    # The buyer raises the dispute on chain first (as the UI does), locking funds.
    tx = escrow.functions.raiseDispute(
        escrow_order_id, Web3.keccak(text=evidence)
    ).build_transaction({
        "from": buyer_account.address,
        "nonce": w3.eth.get_transaction_count(buyer_account.address),
        "gas": 200_000,
        "gasPrice": w3.eth.gas_price,
        "chainId": escrow_info["chain_id"],
    })
    signed = w3.eth.account.sign_transaction(tx, buyer_account.key)
    raw = getattr(signed, "raw_transaction", None) or signed.rawTransaction
    dispute_receipt = w3.eth.wait_for_transaction_receipt(
        w3.eth.send_raw_transaction(raw), timeout=CHAIN_TIMEOUT
    )
    check("dispute raised on the escrow contract", dispute_receipt.status == 1,
          f"block {dispute_receipt.blockNumber}")
    check("escrow status is now Disputed (4)",
          escrow.functions.getStatus(escrow_order_id).call() == 4)

    seller_before = w3.eth.get_balance(seller_account.address)
    buyer_before = w3.eth.get_balance(buyer_account.address)

    status, dispute_response = api("POST", "/api/disputes", {
        "order_id": order_id, "reason": "Item not delivered", "evidence": evidence,
    }, token=buyer_token)
    if not check("dispute accepted by the backend", status == 201, f"HTTP {status}"):
        print(dispute_response)
        return 1

    decision = dispute_response["decision"]
    check("decision engine produced an explained outcome",
          decision["resolution"] in
          {"REFUND_BUYER", "RELEASE_SELLER", "ESCALATE_ADMIN", "PARTIAL_REFUND"},
          f"{decision['resolution']} (score {decision['score']}, "
          f"confidence {decision['confidence']})")
    for reason in decision["reasons"][:3]:
        print(f"         - {reason}")

    time.sleep(1.5)
    final_status = escrow.functions.getStatus(escrow_order_id).call()
    seller_after = w3.eth.get_balance(seller_account.address)
    buyer_after = w3.eth.get_balance(buyer_account.address)

    if decision["resolution"] == "REFUND_BUYER":
        check("smart contract refunded the buyer", final_status == 3 and buyer_after > buyer_before,
              f"escrow status {final_status}, buyer +{w3.from_wei(buyer_after - buyer_before, 'ether')} ETH")
    elif decision["resolution"] == "RELEASE_SELLER":
        check("smart contract released funds to the seller",
              final_status == 2 and seller_after > seller_before,
              f"escrow status {final_status}, seller +{w3.from_wei(seller_after - seller_before, 'ether')} ETH")
    else:
        check("escalated case left the funds locked pending an admin decision",
              final_status == 4, f"escrow status {final_status}")

    status, dispute_detail = api("GET", f"/api/disputes/{dispute_response['dispute']['id']}",
                                 token=buyer_token)
    check("dispute resolution is recorded and retrievable", status == 200,
          f"status={dispute_detail['dispute']['status']}, "
          f"resolution={dispute_detail['dispute']['resolution']}")
    check("dispute evidence was anchored by keccak256 hash",
          bool(dispute_detail["dispute"]["evidence_hash"]),
          dispute_detail["dispute"]["evidence_hash"][:26] + "...")

    # ------------------------------------------------------- 12. analytics
    step("12. Admin analytics reflect the whole activity")
    status, overview = api("GET", "/api/analytics/overview", token=admin_token)
    check("analytics overview available", status == 200,
          f"{overview['total_orders']} orders, {overview['total_disputes']} disputes, "
          f"{overview['blockchain_transactions']} on-chain writes")

    status, chain_stats = api("GET", "/api/analytics/blockchain", token=admin_token)
    timing = chain_stats["processing_seconds"]
    check("blockchain KPI measured from real transactions",
          timing["samples"] > 0 and timing["all_under_threshold"] is True,
          f"{timing['samples']} samples, mean {timing['mean']}s, max {timing['max']}s "
          f"(threshold 30 s)")

    status, records = api("GET", "/api/blockchain/records", token=admin_token)
    check("on-chain audit trail retrievable", status == 200 and len(records) > 0,
          f"{len(records)} records")
    kinds = sorted({r["event_type"] for r in records}) if status == 200 else []
    print(f"         event types on chain: {', '.join(kinds)}")

    # ---------------------------------------------------------------- summary
    passed = sum(1 for _, ok, _ in results if ok)
    total = len(results)
    print("\n" + "=" * 76)
    print(f"  END-TO-END RESULT: {passed}/{total} checks passed")
    print("=" * 76)
    if passed < total:
        print("\n  Failed checks:")
        for label, ok, detail in results:
            if not ok:
                print(f"    - {label}  ({detail})")
    return 0 if passed == total else 1


if __name__ == "__main__":
    sys.exit(main())
