"""SEPOLIA PREFLIGHT — check everything that can be checked before spending gas.

Run this BEFORE `truffle migrate --network sepolia`. It validates the shape and
consistency of your configuration entirely offline, then (optionally) makes a
handful of read-only RPC calls to confirm the endpoint really is Sepolia and
your account really is funded.

    cd backend
    python scripts\\preflight_sepolia.py            # offline checks + RPC checks
    python scripts\\preflight_sepolia.py --offline  # no network at all

SECURITY
--------
This script reads DEPLOYER_PRIVATE_KEY / BACKEND_SIGNER_PRIVATE_KEY from .env
in order to DERIVE the public address from them. It never prints a key, never
logs one, never sends one anywhere, and never writes one to a file. The only
key-derived value it ever displays is the public 0x address, which is public
information by design.

Exit code 0 = ready to deploy. Exit code 1 = at least one blocking problem.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
ENV_PATH = ROOT / ".env"
BUILD_DIR = ROOT / "blockchain" / "build" / "contracts"
SEPOLIA_CHAIN_ID = 11155111

OK, WARN, FAIL = "  [ok]  ", "  [warn]", "  [FAIL]"

problems: list[str] = []
warnings: list[str] = []


def ok(msg: str) -> None:
    print(f"{OK} {msg}")


def warn(msg: str) -> None:
    warnings.append(msg)
    print(f"{WARN} {msg}")


def fail(msg: str) -> None:
    problems.append(msg)
    print(f"{FAIL} {msg}")


def load_env() -> dict[str, str]:
    """Parse .env without importing anything, so this runs even if the
    backend's dependencies are not installed yet."""
    values: dict[str, str] = {}
    if not ENV_PATH.exists():
        return values
    for raw in ENV_PATH.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        value = value.strip().strip('"').strip("'")
        values[key.strip()] = value
    return values


def derive_address(private_key: str) -> str | None:
    """Public address from a private key. The key itself never leaves here."""
    try:
        from eth_account import Account
    except ImportError:
        return None
    try:
        key = private_key if private_key.startswith("0x") else "0x" + private_key
        return Account.from_key(key).address
    except Exception:
        return None


def redact_rpc(url: str) -> str:
    """Show enough of the RPC URL to identify the provider, never the API key."""
    if not url:
        return "(not set)"
    match = re.match(r"^(https?://[^/]+)(/.*)?$", url)
    if not match:
        return "(unparseable)"
    host = match.group(1)
    return f"{host}/***" if match.group(2) else host


# --------------------------------------------------------------------------
def check_env(env: dict[str, str]) -> dict[str, str]:
    print("\n1. .env file")
    print("   " + "-" * 60)

    if not ENV_PATH.exists():
        fail(f".env not found at {ENV_PATH}. Copy .env.example to .env first.")
        return {}
    ok(f".env found at {ENV_PATH}")

    def get(name: str) -> str:
        return (env.get(name) or os.getenv(name) or "").strip()

    network = get("BLOCKCHAIN_NETWORK").lower()
    if network == "sepolia":
        ok("BLOCKCHAIN_NETWORK = sepolia")
    elif not network:
        fail("BLOCKCHAIN_NETWORK is not set. Set it to: sepolia")
    else:
        warn(
            f"BLOCKCHAIN_NETWORK = {network}. Deployment will still work, but the "
            "backend will keep talking to Ganache until you set it to 'sepolia'."
        )

    rpc = get("SEPOLIA_RPC_URL")
    if not rpc:
        fail("SEPOLIA_RPC_URL is not set. Add your Infura/Alchemy Sepolia endpoint.")
    elif not rpc.lower().startswith(("http://", "https://")):
        fail("SEPOLIA_RPC_URL must start with http:// or https://")
    elif "YOUR_" in rpc or "PROJECT_ID" in rpc.upper():
        fail(f"SEPOLIA_RPC_URL still contains the placeholder text: {redact_rpc(rpc)}")
    else:
        ok(f"SEPOLIA_RPC_URL looks well-formed: {redact_rpc(rpc)}")
        if "mainnet" in rpc.lower():
            fail("SEPOLIA_RPC_URL points at MAINNET. Stop. Use a Sepolia endpoint.")

    deployer_key = get("DEPLOYER_PRIVATE_KEY")
    mnemonic = get("DEPLOYER_MNEMONIC")
    deployer_address = None
    if deployer_key:
        bare = deployer_key[2:] if deployer_key.startswith("0x") else deployer_key
        if not re.fullmatch(r"[0-9a-fA-F]{64}", bare):
            fail(
                "DEPLOYER_PRIVATE_KEY is not 64 hex characters "
                f"(the value in .env is {len(bare)} characters long). "
                "MetaMask: Account menu -> Account details -> Show private key."
            )
        else:
            deployer_address = derive_address(bare)
            if deployer_address:
                ok(f"DEPLOYER_PRIVATE_KEY is valid. Deploying account: {deployer_address}")
            else:
                ok("DEPLOYER_PRIVATE_KEY has a valid shape (eth_account not installed, "
                   "so the address was not derived).")
    elif mnemonic:
        if len(mnemonic.split()) < 12:
            fail("DEPLOYER_MNEMONIC does not look like a seed phrase (expect 12 or 24 words).")
        else:
            ok("DEPLOYER_MNEMONIC is set (12+ words).")
    else:
        fail("Neither DEPLOYER_PRIVATE_KEY nor DEPLOYER_MNEMONIC is set. Truffle cannot sign.")

    signer_key = get("BACKEND_SIGNER_PRIVATE_KEY")
    signer_declared = get("BACKEND_SIGNER_ADDRESS")
    signer_address = None
    if signer_key:
        bare = signer_key[2:] if signer_key.startswith("0x") else signer_key
        if not re.fullmatch(r"[0-9a-fA-F]{64}", bare):
            fail(f"BACKEND_SIGNER_PRIVATE_KEY is not 64 hex characters ({len(bare)} given).")
        else:
            signer_address = derive_address(bare)
            if signer_address:
                ok(f"BACKEND_SIGNER_PRIVATE_KEY is valid. Backend signs as: {signer_address}")
    else:
        fail(
            "BACKEND_SIGNER_PRIVATE_KEY is not set. The backend would be able to READ "
            "Sepolia but never write a trust score or a dispute outcome. For the demo, "
            "set it to the SAME key as DEPLOYER_PRIVATE_KEY."
        )

    if signer_declared:
        if not re.fullmatch(r"0x[0-9a-fA-F]{40}", signer_declared):
            fail("BACKEND_SIGNER_ADDRESS is not a valid 0x address (40 hex characters).")
        elif signer_address and signer_declared.lower() != signer_address.lower():
            fail(
                "BACKEND_SIGNER_ADDRESS does not match BACKEND_SIGNER_PRIVATE_KEY.\n"
                f"          .env says   {signer_declared}\n"
                f"          the key is  {signer_address}\n"
                "          The migration authorises the ADDRESS; the backend signs with "
                "the KEY. Mismatched, every backend write reverts as unauthorised."
            )
        else:
            ok(f"BACKEND_SIGNER_ADDRESS agrees with the signing key: {signer_declared}")
    elif signer_address:
        ok("BACKEND_SIGNER_ADDRESS is blank - the deploying account becomes "
           "oracle and arbiter. That is the simplest setup.")

    if deployer_address and signer_address and deployer_address != signer_address:
        warn(
            "The deployer and the backend signer are different accounts. That is "
            "supported (the migration authorises the signer), but BOTH accounts then "
            "need Sepolia ETH."
        )

    # On Ganache the settlement account falls back to the node's last unlocked
    # account. Sepolia exposes no unlocked accounts, so an unset value here
    # means every seller imported from the public dataset - none of whom have a
    # wallet of their own - becomes unpayable, and checkout reports that the
    # escrow is not ready. Catch it here rather than at the till.
    settlement = get("PLATFORM_SETTLEMENT_ADDRESS")
    if not settlement:
        fail(
            "PLATFORM_SETTLEMENT_ADDRESS is not set. On Ganache this falls back to an "
            "unlocked node account, but Sepolia has none, so escrow for every "
            "dataset seller without a wallet would have no payee and checkout would "
            "refuse. Set it to an address you control - the deploying account is "
            "fine for a demo."
        )
    elif not re.fullmatch(r"0x[0-9a-fA-F]{40}", settlement):
        fail("PLATFORM_SETTLEMENT_ADDRESS is not a valid 0x address (40 hex characters).")
    else:
        ok(f"PLATFORM_SETTLEMENT_ADDRESS is set: {settlement}")
        if deployer_address and settlement.lower() == deployer_address.lower():
            warn(
                "The settlement account is also the deployer, oracle and arbiter. "
                "Acceptable for an academic deployment; say so if asked. In "
                "production, the account that holds buyers' funds should not be the "
                "account that rules on their disputes."
            )

    if get("JWT_SECRET") in ("", "change-me", "changeme"):
        warn("JWT_SECRET is unset or still the placeholder. Set a long random string.")

    return {
        "rpc": rpc,
        "deployer_address": deployer_address or "",
        "signer_address": signer_address or "",
        "network": network,
    }


def check_gitignore() -> None:
    print("\n2. Secret hygiene")
    print("   " + "-" * 60)
    gitignore = ROOT / ".gitignore"
    if not gitignore.exists():
        warn(".gitignore not found - make sure .env is never committed.")
        return
    text = gitignore.read_text(encoding="utf-8")
    if re.search(r"^\s*\.env\s*$", text, re.MULTILINE):
        ok(".env is listed in .gitignore and will not be committed.")
    else:
        fail("'.env' is NOT in .gitignore. Add a line containing exactly: .env")

    example = ROOT / ".env.example"
    if example.exists():
        body = example.read_text(encoding="utf-8")
        candidates = re.findall(r"\b[0-9a-fA-F]{64}\b", body)
        # A placeholder is 64 hex characters too, so counting them is not
        # enough. A real secp256k1 key is high-entropy and uses most of the
        # alphabet; 0000...0000 or deadbeef repeated is somebody showing the
        # SHAPE of a key. Judge by distinct characters, not by length.
        leaked = [c for c in candidates if len(set(c.lower())) > 8]
        placeholders = len(candidates) - len(leaked)
        if leaked:
            fail(
                ".env.example appears to contain a REAL 64-hex key. Replace it with "
                "a placeholder before this is ever committed or shared."
            )
        elif placeholders:
            ok(
                f".env.example contains placeholders only "
                f"({placeholders} key-shaped placeholder(s), no real key)."
            )
        else:
            ok(".env.example contains placeholders only.")
    else:
        warn(".env.example not found.")


def check_artifacts() -> None:
    print("\n3. Compiled contracts")
    print("   " + "-" * 60)
    for name in ("TrustRegistry", "MarketplaceEscrow"):
        path = BUILD_DIR / f"{name}.json"
        if not path.exists():
            warn(f"{name}.json not built yet. Run `npx truffle compile` in blockchain\\.")
            continue
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError) as exc:
            fail(f"{name}.json is unreadable: {exc}")
            continue
        if not data.get("bytecode") or data["bytecode"] == "0x":
            fail(f"{name}.json has no bytecode. Recompile.")
            continue
        networks = data.get("networks", {})
        sepolia = networks.get(str(SEPOLIA_CHAIN_ID))
        if sepolia and sepolia.get("address"):
            ok(f"{name} already deployed to Sepolia at {sepolia['address']}")
        else:
            others = ", ".join(sorted(networks)) or "none"
            ok(f"{name} compiled. Not yet on Sepolia (existing networks: {others}).")


def check_rpc(rpc: str, deployer: str, signer: str) -> None:
    print("\n4. Live Sepolia checks (read-only)")
    print("   " + "-" * 60)
    if not rpc:
        warn("Skipped: SEPOLIA_RPC_URL is not set.")
        return
    try:
        from web3 import Web3
    except ImportError:
        warn("Skipped: web3 is not installed. Run `pip install -r backend/requirements.txt`.")
        return

    try:
        w3 = Web3(Web3.HTTPProvider(rpc, request_kwargs={"timeout": 30}))
        if not w3.is_connected():
            fail("Could not reach SEPOLIA_RPC_URL. Check the URL, your API key and your network.")
            return
        chain_id = w3.eth.chain_id
    except Exception as exc:  # noqa: BLE001 - any failure is a preflight failure
        fail(f"RPC call failed: {type(exc).__name__}: {exc}")
        return

    if chain_id != SEPOLIA_CHAIN_ID:
        fail(f"The endpoint reports chain id {chain_id}, not {SEPOLIA_CHAIN_ID} (Sepolia). "
             "This is the wrong network - do NOT deploy.")
        return
    ok(f"Connected. Chain id {chain_id} confirmed as Sepolia.")
    ok(f"Latest block: {w3.eth.block_number}")

    # What the deployment costs depends on the gas PRICE, so a fixed ETH
    # threshold is meaningless. Measured gas for this project on Sepolia:
    # TrustRegistry 9.55M, MarketplaceEscrow 12.16M, and the smoke suite's
    # writes come to roughly 3M more. Price that against whatever the run
    # will actually pay.
    DEPLOY_GAS = 9_550_000 + 12_164_000
    SMOKE_GAS = 3_000_000
    total_gas = DEPLOY_GAS + SMOKE_GAS

    # truffle-config.js reads this from .env, not from the shell environment,
    # so read it the same way the deployment will.
    configured_gwei = (
        load_env().get("SEPOLIA_GAS_PRICE_GWEI")
        or os.environ.get("SEPOLIA_GAS_PRICE_GWEI")
        or ""
    ).strip()
    if configured_gwei:
        try:
            price_wei = int(float(configured_gwei) * 1e9)
            price_note = f"SEPOLIA_GAS_PRICE_GWEI={configured_gwei}"
        except ValueError:
            price_wei, price_note = None, None
            warn(f"SEPOLIA_GAS_PRICE_GWEI is not a number: {configured_gwei!r}")
    else:
        price_wei = None
        price_note = None

    if price_wei is None:
        # No override: the provider's default priority fee dominates, and on a
        # near-idle Sepolia that default is roughly 2.5 gwei - about 140 million
        # times the base fee. Budget for it, and say so.
        price_wei = 2_500_000_000
        price_note = "provider default ~2.5 gwei (no SEPOLIA_GAS_PRICE_GWEI set)"
        warn(
            "SEPOLIA_GAS_PRICE_GWEI is not set, so the provider's default priority "
            "fee applies. On an idle Sepolia that is ~2.5 gwei against a base fee "
            "of a few WEI, which multiplies the cost of this deployment by a "
            "factor of millions. Set SEPOLIA_GAS_PRICE_GWEI=0.1 in .env."
        )

    needed_eth = total_gas * price_wei / 10**18
    ok(
        f"Budget: {total_gas:,} gas at {price_note} = {needed_eth:.5f} ETH "
        "(deploy + smoke suite)"
    )

    for label, address in (("deployer", deployer), ("backend signer", signer)):
        if not address:
            continue
        try:
            wei = w3.eth.get_balance(Web3.to_checksum_address(address))
        except Exception as exc:  # noqa: BLE001
            warn(f"Could not read the {label} balance: {exc}")
            continue
        eth = wei / 10**18
        line = f"{label} {address} holds {eth:.6f} SepoliaETH"
        if eth >= needed_eth:
            ok(line + f" - enough for the {needed_eth:.5f} ETH budget above")
        elif eth > 0:
            warn(
                line
                + f" - the budget above is {needed_eth:.5f} ETH. Either top up at a "
                "faucet or lower SEPOLIA_GAS_PRICE_GWEI."
            )
        else:
            fail(line + " - this account is empty. Get Sepolia ETH from a faucet first.")
        if label == "backend signer" and address == deployer:
            break


def main() -> int:
    parser = argparse.ArgumentParser(description="Validate the Sepolia setup before deploying.")
    parser.add_argument("--offline", action="store_true", help="skip all network calls")
    args = parser.parse_args()

    print("=" * 70)
    print("  SEPOLIA PREFLIGHT")
    print("  No private key is ever printed by this script.")
    print("=" * 70)

    env = load_env()
    resolved = check_env(env)
    check_gitignore()
    check_artifacts()
    if args.offline:
        print("\n4. Live Sepolia checks")
        print("   " + "-" * 60)
        print(f"{OK} Skipped (--offline).")
    else:
        check_rpc(
            resolved.get("rpc", ""),
            resolved.get("deployer_address", ""),
            resolved.get("signer_address", ""),
        )

    print("\n" + "=" * 70)
    if problems:
        print(f"  RESULT: NOT READY - {len(problems)} blocking problem(s)")
        for i, item in enumerate(problems, 1):
            print(f"    {i}. {item}")
        if warnings:
            print(f"\n  plus {len(warnings)} warning(s) above.")
        print("=" * 70)
        return 1

    if warnings:
        print(f"  RESULT: READY, with {len(warnings)} warning(s) - review them above.")
    else:
        print("  RESULT: READY TO DEPLOY")
    print("  Next:  cd blockchain  &&  npx truffle migrate --network sepolia")
    print("=" * 70)
    return 0


if __name__ == "__main__":
    sys.exit(main())
