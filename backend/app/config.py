"""Central configuration. All secrets come from environment variables only.

Never hard-code private keys, RPC URLs or API keys in this file.
See `.env.example` at the repository root for the variables this project reads.
"""
from __future__ import annotations

import os
from functools import lru_cache
from pathlib import Path

from dotenv import load_dotenv

# This file is at <repo>/backend/app/config.py, so the repo root is two levels up.
ROOT_DIR = Path(__file__).resolve().parents[2]
BACKEND_DIR = ROOT_DIR / "backend"
ML_DIR = ROOT_DIR / "ml"
BLOCKCHAIN_DIR = ROOT_DIR / "blockchain"
FRONTEND_DIR = ROOT_DIR / "frontend"

load_dotenv(ROOT_DIR / ".env")


def _bool(name: str, default: bool = False) -> bool:
    return os.getenv(name, str(default)).strip().lower() in {"1", "true", "yes", "on"}


class Settings:
    """Runtime settings resolved from the environment."""

    # ---------------------------------------------------------------- app
    APP_NAME: str = "Blockchain-AI Enhanced ONDC Marketplace"
    API_PREFIX: str = "/api"
    ENV: str = os.getenv("APP_ENV", "development")
    DEBUG: bool = _bool("APP_DEBUG", True)

    # ----------------------------------------------------------- database
    # SQLite is the zero-setup development default.
    # For the final project set DATABASE_URL to PostgreSQL or MySQL, e.g.
    #   postgresql+psycopg2://ondc:ondc@localhost:5432/ondc
    #   mysql+pymysql://ondc:ondc@localhost:3306/ondc
    DATABASE_URL: str = os.getenv(
        "DATABASE_URL", f"sqlite:///{(BACKEND_DIR / 'ondc.db').as_posix()}"
    )

    # --------------------------------------------------------------- auth
    # This default is published in the repository, so it is usable ONLY in
    # development. `validate_for_runtime()` refuses to start with it in any
    # other environment - otherwise anyone reading this file could forge an
    # admin token for a deployed instance.
    DEFAULT_JWT_SECRET: str = "dev-only-insecure-secret-change-me"
    JWT_SECRET: str = os.getenv("JWT_SECRET", DEFAULT_JWT_SECRET)
    JWT_ALGORITHM: str = os.getenv("JWT_ALGORITHM", "HS256")
    JWT_EXPIRE_MINUTES: int = int(os.getenv("JWT_EXPIRE_MINUTES", "480"))

    # Auth throttling. Deliberately simple and in-process: this is a
    # single-process academic prototype, so a shared store would be
    # over-engineering. Documented as a limitation.
    AUTH_RATE_LIMIT_ATTEMPTS: int = int(os.getenv("AUTH_RATE_LIMIT_ATTEMPTS", "10"))
    AUTH_RATE_LIMIT_WINDOW_SECONDS: int = int(os.getenv("AUTH_RATE_LIMIT_WINDOW_SECONDS", "300"))
    # Wallet-ownership challenges expire quickly; a replayed signature is
    # worthless once the nonce is gone.
    WALLET_CHALLENGE_TTL_SECONDS: int = int(os.getenv("WALLET_CHALLENGE_TTL_SECONDS", "300"))

    # ---------------------------------------------------------------- CORS
    CORS_ORIGINS: list[str] = [
        o.strip()
        for o in os.getenv(
            "CORS_ORIGINS",
            "http://localhost:8000,http://127.0.0.1:8000,http://localhost:5173",
        ).split(",")
        if o.strip()
    ]

    # --------------------------------------------------------- blockchain
    # NETWORK is "ganache" (local development) or "sepolia" (Ethereum testnet).
    BLOCKCHAIN_NETWORK: str = os.getenv("BLOCKCHAIN_NETWORK", "ganache")
    GANACHE_RPC_URL: str = os.getenv("GANACHE_RPC_URL", "http://127.0.0.1:8545")
    # Where escrow settles for a seller who has not linked a wallet of their
    # own. Most sellers in this catalogue are imported dataset participants
    # and have no Ethereum address; rather than refuse payment for their
    # listings, the escrow pays a platform-operated settlement account that
    # holds the funds on their behalf. This is how a real marketplace treats
    # a seller who has not yet onboarded a payout method. It is labelled as
    # such everywhere it appears and never presented as the seller's wallet.
    # Unset on a local chain means "use a spare unlocked account".
    PLATFORM_SETTLEMENT_ADDRESS: str = os.getenv("PLATFORM_SETTLEMENT_ADDRESS", "")
    # Share of buyers served the popularity baseline instead of the hybrid
    # engine. The KPI asks for a CTR improvement, and a click-through rate can
    # only be compared against something - so a slice of traffic gets the
    # control arm. 0.0 turns the experiment off and serves everyone the hybrid.
    # Assignment is a hash of the buyer id, so a given buyer always sees the
    # same arm: a user who flipped between arms would make the comparison
    # meaningless.
    RECOMMENDATION_AB_SPLIT: float = float(os.getenv("RECOMMENDATION_AB_SPLIT", "0.5"))
    SEPOLIA_RPC_URL: str = os.getenv("SEPOLIA_RPC_URL", "")
    # Server-side signer used ONLY for administrative on-chain writes
    # (trust-score updates, dispute outcomes). Buyer payments are signed in
    # MetaMask by the buyer and never touch the server.
    BACKEND_SIGNER_PRIVATE_KEY: str = os.getenv("BACKEND_SIGNER_PRIVATE_KEY", "")
    # Public address of the signer above. Optional: the client derives the
    # address from the key. When it IS set it is checked against the derived
    # address, which catches a key/address mismatch before it wastes gas.
    BACKEND_SIGNER_ADDRESS: str = os.getenv("BACKEND_SIGNER_ADDRESS", "")
    CHAIN_ID_GANACHE: int = int(os.getenv("CHAIN_ID_GANACHE", "1337"))
    CHAIN_ID_SEPOLIA: int = 11155111
    EXPLORER_BASE_SEPOLIA: str = "https://sepolia.etherscan.io"
    BLOCKCHAIN_BUILD_DIR: Path = BLOCKCHAIN_DIR / "build" / "contracts"
    # If blockchain is unreachable the app degrades gracefully instead of crashing.
    BLOCKCHAIN_REQUIRED: bool = _bool("BLOCKCHAIN_REQUIRED", False)
    # Seconds to wait for a transaction receipt. Ganache mines instantly;
    # Sepolia has a ~12s block time and can be congested, so a 120s default
    # there prevents a spurious timeout on a transaction that is simply queued.
    CHAIN_RECEIPT_TIMEOUT_GANACHE: int = int(os.getenv("CHAIN_RECEIPT_TIMEOUT_GANACHE", "30"))
    CHAIN_RECEIPT_TIMEOUT_SEPOLIA: int = int(os.getenv("CHAIN_RECEIPT_TIMEOUT_SEPOLIA", "180"))
    # Demo price scale: how many catalogue currency units equal 1 ETH. On
    # Ganache ether is free, so a low number keeps the numbers readable. On
    # Sepolia every order spends real faucet ether, so the default is raised
    # sharply to keep a demo purchase near 0.0002 ETH instead of 0.005 ETH.
    DEMO_UNITS_PER_ETH_GANACHE: float = float(os.getenv("DEMO_UNITS_PER_ETH_GANACHE", "500000"))
    DEMO_UNITS_PER_ETH_SEPOLIA: float = float(os.getenv("DEMO_UNITS_PER_ETH_SEPOLIA", "10000000"))

    # ------------------------------------------------------------------ ml
    ML_MODEL_DIR: Path = ML_DIR / "models"
    FRAUD_MODEL_PATH: Path = ML_DIR / "models" / "order_risk_model.joblib"
    FRAUD_HIGH_RISK_THRESHOLD: float = float(os.getenv("FRAUD_HIGH_RISK_THRESHOLD", "0.70"))
    FRAUD_MEDIUM_RISK_THRESHOLD: float = float(os.getenv("FRAUD_MEDIUM_RISK_THRESHOLD", "0.35"))

    @property
    def rpc_url(self) -> str:
        if self.BLOCKCHAIN_NETWORK.lower() == "sepolia":
            return self.SEPOLIA_RPC_URL
        return self.GANACHE_RPC_URL

    @property
    def chain_id(self) -> int:
        if self.BLOCKCHAIN_NETWORK.lower() == "sepolia":
            return self.CHAIN_ID_SEPOLIA
        return self.CHAIN_ID_GANACHE

    @property
    def is_public_testnet(self) -> bool:
        return self.BLOCKCHAIN_NETWORK.lower() == "sepolia"

    @property
    def CHAIN_RECEIPT_TIMEOUT(self) -> int:
        """Receipt wait, in seconds, appropriate to the active network."""
        if self.is_public_testnet:
            return self.CHAIN_RECEIPT_TIMEOUT_SEPOLIA
        return self.CHAIN_RECEIPT_TIMEOUT_GANACHE

    @property
    def demo_units_per_eth(self) -> float:
        """Catalogue currency units per 1 ETH, scaled to the active network."""
        if self.is_public_testnet:
            return self.DEMO_UNITS_PER_ETH_SEPOLIA
        return self.DEMO_UNITS_PER_ETH_GANACHE

    def explorer_tx_url(self, tx_hash: str) -> str | None:
        if self.BLOCKCHAIN_NETWORK.lower() == "sepolia":
            return f"{self.EXPLORER_BASE_SEPOLIA}/tx/{tx_hash}"
        return None  # a local Ganache chain has no public block explorer

    def explorer_address_url(self, address: str) -> str | None:
        if self.BLOCKCHAIN_NETWORK.lower() == "sepolia":
            return f"{self.EXPLORER_BASE_SEPOLIA}/address/{address}"
        return None


    # ------------------------------------------------------------ guards
    def validate_for_runtime(self) -> list[str]:
        """Return fatal misconfigurations for a non-development environment.

        Called at application startup. Development is deliberately permissive
        so the demo runs with no setup; anything else must supply its own
        secret.
        """
        problems: list[str] = []
        if self.ENV.lower() in {"development", "dev", "test", "testing"}:
            return problems
        if self.JWT_SECRET == self.DEFAULT_JWT_SECRET or len(self.JWT_SECRET) < 32:
            problems.append(
                "JWT_SECRET is unset, still the published development default, or shorter "
                "than 32 characters. Generate one with: "
                'python -c "import secrets; print(secrets.token_urlsafe(48))"'
            )
        if self.DEBUG:
            problems.append("APP_DEBUG must be false outside development.")
        return problems


@lru_cache
def get_settings() -> Settings:
    return Settings()


settings = get_settings()
