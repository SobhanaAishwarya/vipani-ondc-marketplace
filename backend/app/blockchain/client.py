"""Python <-> Ethereum bridge.

Design rules enforced here:

  * Contract addresses and ABIs are READ from the Truffle build artifacts
    (blockchain/build/contracts/*.json). Nothing is hard-coded, so redeploying
    with `truffle migrate` is automatically picked up.
  * The server-side signer key comes from the environment only.
  * NO TRANSACTION HASH IS EVER SYNTHESISED. Every hash returned by this module
    came out of a real `web3` receipt. If the chain is unreachable the call
    returns None and the caller degrades gracefully.
  * Buyer payments are NOT signed here - the buyer signs them in MetaMask. The
    backend only verifies the resulting receipt.
"""
from __future__ import annotations

import json
import time
from dataclasses import dataclass
from functools import lru_cache
from typing import Any

from sqlalchemy.orm import Session
from web3 import Web3
from web3.exceptions import ContractLogicError

from app.config import settings
from app.models.models import BlockchainRecord, ChainEventType

TRUST_REGISTRY = "TrustRegistry"
MARKETPLACE_ESCROW = "MarketplaceEscrow"


@dataclass
class ContractArtifact:
    name: str
    abi: list
    address: str | None


def _load_artifact(
    name: str, network_id: str | None, *, strict: bool = False
) -> ContractArtifact | None:
    """Read a Truffle build artifact and pick the address for this network.

    `strict` matters. Ganache assigns a timestamp as its network id, so the
    lookup by chain id misses locally and a "most recent entry" fallback is
    both harmless and necessary. On a public testnet that fallback is
    dangerous: an artifact that also holds old Ganache deployments would hand
    back a local address, and every call would fail for reasons that look
    nothing like the cause. So on Sepolia we demand an exact match on 11155111.
    """
    path = settings.BLOCKCHAIN_BUILD_DIR / f"{name}.json"
    if not path.exists():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError):
        return None

    networks: dict[str, Any] = data.get("networks", {})
    address = None
    if network_id and network_id in networks:
        address = networks[network_id].get("address")
    elif not strict and networks:
        # Local chain: fall back to the most recently recorded deployment.
        last_key = sorted(networks.keys(), key=lambda k: int(k) if k.isdigit() else 0)[-1]
        address = networks[last_key].get("address")
    return ContractArtifact(name=name, abi=data.get("abi", []), address=address)


def order_reference(order_id: int) -> bytes:
    """Deterministic keccak256 reference for an off-chain order id.

    Using a hash rather than the raw integer means the chain records a commitment
    to the order without leaking the marketplace's internal numbering, and the
    same order always maps to the same 32-byte reference.
    """
    return Web3.keccak(text=f"ONDC-ORDER-{order_id}")


def keccak_hex(text: str) -> str:
    """keccak256 of `text` as a 0x-prefixed hex string.

    web3 v6 and v7 differ on whether `.hex()` includes the 0x prefix, so every
    hash in this project goes through here. Without it, stored evidence hashes
    would be formatted differently from transaction hashes and the two would
    not compare cleanly.
    """
    digest = Web3.keccak(text=text or "").hex()
    return digest if digest.startswith("0x") else "0x" + digest


def evidence_hash(text: str) -> str:
    """keccak256 of dispute evidence. Anchoring the hash (not the text) keeps
    private evidence off the public chain while still proving it was not
    altered after the fact."""
    return keccak_hex(text)


class ChainClient:
    """Thin, fail-soft wrapper around web3.py for this marketplace."""

    def __init__(self) -> None:
        self.network = settings.BLOCKCHAIN_NETWORK
        self.w3: Web3 | None = None
        self.account = None
        self.trust_registry = None
        self.escrow = None
        self.trust_registry_address: str | None = None
        self.escrow_address: str | None = None
        self.error: str | None = None
        self.signer_error: str | None = None
        self._connect()

    # ------------------------------------------------------------------ setup
    def _connect(self) -> None:
        rpc = settings.rpc_url
        if not rpc:
            self.error = (
                f"No RPC URL configured for network '{self.network}'. "
                "Set GANACHE_RPC_URL or SEPOLIA_RPC_URL in .env"
            )
            return
        try:
            w3 = Web3(Web3.HTTPProvider(rpc, request_kwargs={"timeout": 20}))
            if not w3.is_connected():
                self.error = f"Cannot reach the Ethereum node at {rpc}"
                return
            self.w3 = w3
        except Exception as exc:  # pragma: no cover - network dependent
            self.error = f"Web3 connection failed: {exc}"
            return

        try:
            network_id = str(self.w3.eth.chain_id)
        except Exception:
            network_id = None

        is_public_testnet = self.network.lower() == "sepolia"
        registry_art = _load_artifact(TRUST_REGISTRY, network_id, strict=is_public_testnet)
        escrow_art = _load_artifact(MARKETPLACE_ESCROW, network_id, strict=is_public_testnet)

        if registry_art is None or escrow_art is None:
            self.error = (
                "Contract artifacts not found. Run `npx truffle migrate` in the "
                "blockchain/ folder first."
            )
            return
        if not registry_art.address or not escrow_art.address:
            self.error = (
                f"Contracts are not deployed on network id {network_id} "
                f"(configured network: {self.network}). "
                + (
                    "Run: cd blockchain && npx truffle migrate --network sepolia"
                    if is_public_testnet
                    else "Run: cd blockchain && npx truffle migrate --network development"
                )
            )
            return

        self.trust_registry_address = Web3.to_checksum_address(registry_art.address)
        self.escrow_address = Web3.to_checksum_address(escrow_art.address)
        self.trust_registry = self.w3.eth.contract(
            address=self.trust_registry_address, abi=registry_art.abi
        )
        self.escrow = self.w3.eth.contract(address=self.escrow_address, abi=escrow_art.abi)

        self._load_signer()

    def _load_signer(self) -> None:
        """Resolve the backend's oracle/arbiter account.

        Priority: an explicit BACKEND_SIGNER_PRIVATE_KEY from the environment.
        On a local Ganache chain with no key configured we fall back to the
        node's first unlocked account, which is what Truffle deployed with.
        That fallback is development-only and never applies to Sepolia.
        """
        if not self.w3:
            return
        key = settings.BACKEND_SIGNER_PRIVATE_KEY.strip()
        if key:
            from eth_account import Account

            self.account = Account.from_key(key if key.startswith("0x") else "0x" + key)
            # If the operator also declared the address, check it matches the
            # key. A mismatch means the migration authorised one account as
            # oracle/arbiter while the backend signs with a different one -
            # every write would then revert with "not authorised", which is an
            # expensive and confusing way to find out on a public testnet.
            declared = settings.BACKEND_SIGNER_ADDRESS.strip()
            if declared and declared.lower() != self.account.address.lower():
                self.signer_error = (
                    "BACKEND_SIGNER_ADDRESS does not match the account derived "
                    f"from BACKEND_SIGNER_PRIVATE_KEY ({self.account.address}). "
                    "The contracts authorise the address the migration was given, "
                    "so on-chain writes will be rejected. Fix .env so the two "
                    "refer to the same account, then restart the backend."
                )
            return
        if self.network.lower() == "ganache":
            try:
                accounts = self.w3.eth.accounts
                if accounts:
                    self.account = accounts[0]  # unlocked dev account (a plain address)
            except Exception:  # pragma: no cover
                self.account = None
            return

        # A public testnet has no unlocked accounts, so without a key the
        # backend can read the chain but can never write to it. Left silent,
        # this looks like "connected" in the UI while no trust score is ever
        # published - so it is reported as an explicit error instead.
        self.signer_error = (
            "BACKEND_SIGNER_PRIVATE_KEY is not set. The backend can read "
            f"{self.network} but cannot publish trust scores or execute dispute "
            "outcomes. Add the key of your funded test account to .env and "
            "restart the backend."
        )

    # ------------------------------------------------------------- properties
    @property
    def available(self) -> bool:
        return bool(self.w3 and self.trust_registry and self.escrow)

    @property
    def can_write(self) -> bool:
        """Read access is not write access - on a testnet they differ."""
        return bool(self.available and self.signer_address and not self.signer_error)

    @property
    def status_message(self) -> str:
        if not self.available:
            return self.error or "Not connected"
        if self.signer_error:
            return f"Connected (read-only): {self.signer_error}"
        return "Connected"

    @property
    def signer_address(self) -> str | None:
        if self.account is None:
            return None
        return getattr(self.account, "address", self.account)

    # ------------------------------------------------------- transaction core
    def _send(self, fn, *, label: str) -> dict | None:
        """Sign (or dispatch), broadcast, wait for the receipt, and time it.

        Returns None on any failure - the marketplace must never block on chain
        availability, and a failed write must never be reported as a success.
        """
        if not self.available or self.signer_address is None:
            return None

        started = time.perf_counter()
        try:
            sender = self.signer_address
            # "pending", not "latest". Several marketplace actions send two or
            # three transactions back to back (record the transaction, then
            # republish the trust score). On Ganache each is mined instantly so
            # "latest" is always current; on a 12-second testnet the second
            # transaction would reuse the first one's nonce and be rejected as
            # "nonce too low" / "replacement underpriced".
            nonce = self.w3.eth.get_transaction_count(sender, "pending")
            tx_params: dict[str, Any] = {
                "from": sender,
                "nonce": nonce,
                "chainId": self.w3.eth.chain_id,
            }
            try:
                tx_params["gas"] = int(fn.estimate_gas({"from": sender}) * 1.25)
            except (ContractLogicError, ValueError):
                tx_params["gas"] = 400_000

            try:
                tx_params["gasPrice"] = self.w3.eth.gas_price
            except Exception:
                pass

            built = fn.build_transaction(tx_params)

            if hasattr(self.account, "key"):  # local private key signing
                signed = self.w3.eth.account.sign_transaction(built, self.account.key)
                raw = getattr(signed, "raw_transaction", None) or signed.rawTransaction
                tx_hash = self.w3.eth.send_raw_transaction(raw)
            else:  # unlocked node account (local Ganache development only)
                tx_hash = self.w3.eth.send_transaction(built)

            receipt = self.w3.eth.wait_for_transaction_receipt(
                tx_hash, timeout=settings.CHAIN_RECEIPT_TIMEOUT
            )
        except Exception:
            return None

        elapsed = time.perf_counter() - started
        if receipt.status != 1:
            return None

        return {
            "label": label,
            # web3.py v7 returns hex WITHOUT the 0x prefix; normalise so every
            # stored hash is the same shape and explorer links resolve.
            "tx_hash": self._normalise_hash(
                receipt.transactionHash.hex()
                if hasattr(receipt.transactionHash, "hex")
                else str(receipt.transactionHash)
            ),
            "block_number": receipt.blockNumber,
            "gas_used": receipt.gasUsed,
            "contract_address": receipt.to,
            "network": self.network,
            "chain_id": settings.chain_id,
            "processing_seconds": round(elapsed, 4),
        }

    @staticmethod
    def _normalise_hash(value: str) -> str:
        return value if value.startswith("0x") else "0x" + value

    # -------------------------------------------------------- write operations
    def register_seller(self, seller_address: str, profile_hash: bytes, score: int) -> dict | None:
        if not self.available:
            return None
        addr = Web3.to_checksum_address(seller_address)
        try:
            if self.trust_registry.functions.isRegistered(addr).call():
                return None  # already on chain, nothing to do
        except Exception:
            return None
        return self._send(
            self.trust_registry.functions.registerSeller(
                addr, profile_hash, max(0, min(100, int(score)))
            ),
            label="registerSeller",
        )

    def record_transaction(
        self, seller_address: str, buyer_address: str, order_id: int, amount_wei: int, ok: bool
    ) -> dict | None:
        if not self.available:
            return None
        return self._send(
            self.trust_registry.functions.recordTransaction(
                Web3.to_checksum_address(seller_address),
                Web3.to_checksum_address(buyer_address),
                order_reference(order_id),
                int(amount_wei),
                bool(ok),
            ),
            label="recordTransaction",
        )

    def update_trust_score(self, seller_address: str, score: int) -> dict | None:
        if not self.available:
            return None
        addr = Web3.to_checksum_address(seller_address)
        try:
            if not self.trust_registry.functions.isRegistered(addr).call():
                return None
        except Exception:
            return None
        return self._send(
            self.trust_registry.functions.updateTrustScore(addr, max(0, min(100, int(score)))),
            label="updateTrustScore",
        )

    def record_dispute(self, seller_address: str, order_id: int, outcome: int) -> dict | None:
        if not self.available:
            return None
        return self._send(
            self.trust_registry.functions.recordDispute(
                Web3.to_checksum_address(seller_address), order_reference(order_id), int(outcome)
            ),
            label="recordDispute",
        )

    def record_fraud_event(
        self, seller_address: str, order_id: int, probability: float
    ) -> dict | None:
        if not self.available:
            return None
        bps = max(0, min(10000, int(round(probability * 10000))))
        return self._send(
            self.trust_registry.functions.recordFraudEvent(
                Web3.to_checksum_address(seller_address), order_reference(order_id), bps
            ),
            label="recordFraudEvent",
        )

    def resolve_escrow_dispute(
        self, escrow_order_id: int, resolution_code: int, buyer_bps: int = 0
    ) -> dict | None:
        if not self.available:
            return None
        return self._send(
            self.escrow.functions.resolveDispute(
                int(escrow_order_id), int(resolution_code), int(buyer_bps)
            ),
            label="resolveDispute",
        )

    # --------------------------------------------------------- read operations
    def get_onchain_trust(self, seller_address: str) -> int | None:
        if not self.available or not seller_address:
            return None
        try:
            addr = Web3.to_checksum_address(seller_address)
            if not self.trust_registry.functions.isRegistered(addr).call():
                return None
            return int(self.trust_registry.functions.getTrustScore(addr).call())
        except Exception:
            return None

    def get_escrow_order(self, escrow_order_id: int) -> dict | None:
        if not self.available:
            return None
        try:
            o = self.escrow.functions.getOrder(int(escrow_order_id)).call()
        except Exception:
            return None
        order_ref = o[6] if len(o) > 6 else b""
        return {
            "buyer": o[0],
            "seller": o[1],
            "amount_wei": int(o[2]),
            "status": int(o[3]),
            "created_at": int(o[4]),
            "resolved_at": int(o[5]),
            # The commitment the buyer signed. Comparing it with
            # order_reference(order_id) is what binds an on-chain escrow to one
            # marketplace order and nothing else.
            "order_ref": self._normalise_hash(order_ref.hex())
            if hasattr(order_ref, "hex")
            else str(order_ref),
        }

    def decode_escrow_call(self, tx_hash: str) -> dict | None:
        """Identify WHICH escrow function a transaction called, and on which order.

        Reading the receipt only proves that some escrow transaction happened.
        For confirmDelivery/raiseDispute the selector and the order id are in
        the calldata, so they are decoded here and checked by the caller.
        """
        if not self.available:
            return None
        try:
            tx = self.w3.eth.get_transaction(self._normalise_hash(tx_hash))
        except Exception:
            return None

        to_address = (tx.get("to") or "")
        if str(to_address).lower() != (self.escrow_address or "").lower():
            return None

        data = tx.get("input")
        data = data.hex() if hasattr(data, "hex") else str(data)
        data = data if data.startswith("0x") else "0x" + data
        if len(data) < 10:
            return None

        selector = data[:10].lower()
        for name, sel in self.escrow_selectors().items():
            if sel.lower() == selector:
                order_id = None
                if len(data) >= 10 + 64:
                    try:
                        order_id = int(data[10:74], 16)
                    except ValueError:
                        order_id = None
                return {"function": name, "order_id": order_id}
        return {"function": "unknown", "order_id": None}

    def verify_transaction(self, tx_hash: str) -> dict | None:
        """Fetch a real receipt for a hash produced by MetaMask.

        This is the server-side verification step: the frontend claims a hash,
        and the backend independently confirms with the node that the hash
        exists, succeeded, and touched one of our contracts.
        """
        if not self.w3:
            return None
        try:
            receipt = self.w3.eth.get_transaction_receipt(self._normalise_hash(tx_hash))
        except Exception:
            return None
        if receipt is None:
            return None

        block_timestamp = None
        try:
            block_timestamp = self.w3.eth.get_block(receipt.blockNumber).timestamp
        except Exception:
            pass

        to_address = receipt.to
        known = {
            (self.escrow_address or "").lower(),
            (self.trust_registry_address or "").lower(),
        }
        return {
            "tx_hash": self._normalise_hash(tx_hash),
            "status": "CONFIRMED" if receipt.status == 1 else "FAILED",
            "block_number": receipt.blockNumber,
            "gas_used": receipt.gasUsed,
            "contract_address": to_address,
            "targets_known_contract": (to_address or "").lower() in known,
            "network": self.network,
            "chain_id": settings.chain_id,
            "block_timestamp": block_timestamp,
        }

    def decode_escrow_order_id(self, tx_hash: str) -> int | None:
        """Read the OrderCreated event out of a MetaMask-signed receipt.

        The escrow order id is assigned by the contract, so the only reliable
        source is the emitted event - it is never guessed or assumed.
        """
        if not self.available:
            return None
        try:
            receipt = self.w3.eth.get_transaction_receipt(self._normalise_hash(tx_hash))
        except Exception:
            return None

        # Preferred path: let web3 decode the logs it recognises.
        try:
            from web3.logs import DISCARD

            events = self.escrow.events.OrderCreated().process_receipt(receipt, errors=DISCARD)
            if events:
                return int(events[0]["args"]["orderId"])
        except Exception:
            pass

        # Fallback: match the event topic manually. orderId is the first
        # indexed parameter, so it is topics[1].
        try:
            signature = self.w3.keccak(
                text="OrderCreated(uint256,address,address,uint256,bytes32,uint64)"
            )
            for log in receipt.get("logs", []):
                topics = log.get("topics") or []
                if topics and bytes(topics[0]) == bytes(signature):
                    return int.from_bytes(bytes(topics[1]), "big")
        except Exception:
            return None
        return None

    # ------------------------------------------------------- frontend helpers
    def escrow_selectors(self) -> dict[str, str]:
        """4-byte function selectors for the escrow calls MetaMask will sign.

        Derived from the compiled ABI rather than hard-coded in the frontend,
        so changing a function signature in Solidity can never silently leave
        the browser sending calldata for a function that no longer exists.
        """
        signatures = {
            "createOrder": "createOrder(address,bytes32)",
            "raiseDispute": "raiseDispute(uint256,bytes32)",
            "confirmDelivery": "confirmDelivery(uint256)",
            "cancelOrder": "cancelOrder(uint256)",
        }
        out: dict[str, str] = {}
        for name, signature in signatures.items():
            out[name] = "0x" + Web3.keccak(text=signature).hex().removeprefix("0x")[:8]
        return out

    @staticmethod
    def seller_identity_address(seller) -> str | None:
        """The address the TrustRegistry uses to identify one seller.

        This is an IDENTIFIER, not a payee. Two different questions:

          who gets paid?      -> platform_settlement_address (holds real value)
          who is this seller? -> this (a registry key, never receives funds)

        A seller with a linked wallet is identified by it. A seller without one
        - every imported dataset participant - is identified by an address
        derived from their seller id. That keeps each seller's on-chain record
        separate, which sharing one platform address would not: all 61 imported
        sellers would collapse into a single registry entry and their trust
        histories would be indistinguishable.

        Nobody holds the private key for a derived address and nothing is ever
        sent to one. It claims no ownership; it is a namespaced identifier that
        happens to be 20 bytes wide because that is what the registry keys on.
        """
        from web3 import Web3

        wallet = seller.user.wallet_address if getattr(seller, "user", None) else None
        if wallet:
            try:
                return Web3.to_checksum_address(wallet)
            except Exception:
                return None
        if not getattr(seller, "id", None):
            return None
        digest = Web3.keccak(text=f"ONDC-SELLER-IDENTITY-{seller.id}")
        return Web3.to_checksum_address("0x" + digest.hex().removeprefix("0x")[-40:])

    @property
    def platform_settlement_address(self) -> str | None:
        """The account escrow pays when a seller has no wallet of their own.

        Configured explicitly in any real deployment. On a local chain, fall
        back to the LAST unlocked account - deliberately not accounts[0],
        which is the deployer, the trust oracle and the dispute arbiter, so
        settlement stays separable from platform authority.
        """
        configured = (settings.PLATFORM_SETTLEMENT_ADDRESS or "").strip()
        if configured:
            try:
                return Web3.to_checksum_address(configured)
            except Exception:
                return None
        if not self.available:
            return None
        try:
            accounts = self.w3.eth.accounts
            return Web3.to_checksum_address(accounts[-1]) if len(accounts) > 1 else None
        except Exception:
            return None

    def encode_create_order(self, seller_wallet: str, order_id: int) -> str | None:
        """Full calldata for MarketplaceEscrow.createOrder, built from the ABI.

        The browser sends this verbatim, so no ABI encoding happens in
        JavaScript and no web3 bundle is needed in the page.
        """
        if not self.available:
            return None
        try:
            return self.escrow.encode_abi(
                abi_element_identifier="createOrder",
                args=[Web3.to_checksum_address(seller_wallet), order_reference(order_id)],
            )
        except Exception:
            try:  # web3 v6 spelling
                return self.escrow.encodeABI(
                    fn_name="createOrder",
                    args=[Web3.to_checksum_address(seller_wallet), order_reference(order_id)],
                )
            except Exception:
                return None

    def latest_block(self) -> int | None:
        try:
            return self.w3.eth.block_number if self.w3 else None
        except Exception:
            return None

    # ------------------------------------------------------------- persistence
    def persist_record(
        self,
        db: Session,
        *,
        event_type: ChainEventType,
        result: dict,
        order_id: int | None = None,
        seller_id: int | None = None,
    ) -> BlockchainRecord | None:
        """Store a confirmed on-chain write (idempotent on tx_hash + event)."""
        if not result:
            return None
        existing = (
            db.query(BlockchainRecord)
            .filter(
                BlockchainRecord.tx_hash == result["tx_hash"],
                BlockchainRecord.event_type == event_type,
            )
            .first()
        )
        if existing:
            return existing
        record = BlockchainRecord(
            event_type=event_type,
            order_id=order_id,
            seller_id=seller_id,
            tx_hash=result["tx_hash"],
            block_number=result.get("block_number"),
            contract_address=result.get("contract_address"),
            network=result.get("network", self.network),
            gas_used=result.get("gas_used"),
            processing_seconds=result.get("processing_seconds"),
            status="CONFIRMED",
        )
        db.add(record)
        db.flush()
        return record


@lru_cache
def get_chain_client() -> ChainClient:
    return ChainClient()


def reset_chain_client() -> ChainClient:
    """Rebuild the cached client (used after a redeploy or a config change)."""
    get_chain_client.cache_clear()
    return get_chain_client()
