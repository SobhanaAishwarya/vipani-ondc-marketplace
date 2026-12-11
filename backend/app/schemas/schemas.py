"""Pydantic request/response models.

These double as the input-validation layer: every value that reaches the ORM has
already been type- and range-checked here, which together with SQLAlchemy's
parameter binding is what keeps SQL injection out of the application.
"""
from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel, ConfigDict, EmailStr, Field, field_validator, model_validator

from app.models.models import (
    DisputeResolution,
    DisputeStatus,
    InteractionType,
    OrderStatus,
    RiskLevel,
    SourceType,
    TransactionStatus,
    UserRole,
    VerificationStatus,
)

ETH_ADDRESS = r"^0x[a-fA-F0-9]{40}$"

# A deliberately short denylist of the passwords that actually appear in
# credential-stuffing lists for this length. A full breached-password check
# (e.g. Have I Been Pwned's k-anonymity API) would be the production answer;
# it needs an outbound call per signup, which this offline project avoids.
COMMON_PASSWORDS = {
    "password", "password1", "password123", "passw0rd", "12345678", "123456789",
    "1234567890", "qwerty123", "qwertyuiop", "letmein1", "welcome1", "admin123",
    "iloveyou", "abc12345", "111111111", "sunshine1", "princess1", "football1",
    "changeme", "secret123", "test1234", "demo1234",
}


def validate_password_strength(value: str, *, email: str | None = None) -> str:
    """Reject the passwords that online guessing actually finds.

    Length alone is a weak policy, so this also requires two character classes
    and blocks the obvious dictionary entries and email-derived passwords.
    """
    if value.lower() in COMMON_PASSWORDS:
        raise ValueError("This password is too common. Choose something less predictable.")

    classes = sum(
        [
            any(c.islower() for c in value),
            any(c.isupper() for c in value),
            any(c.isdigit() for c in value),
            any(not c.isalnum() for c in value),
        ]
    )
    if classes < 2:
        raise ValueError(
            "Use at least two of: lowercase, uppercase, digits, symbols."
        )

    if email:
        local = email.split("@")[0].lower()
        if len(local) >= 4 and local in value.lower():
            raise ValueError("The password must not contain your email address.")
    return value


class ORMModel(BaseModel):
    model_config = ConfigDict(from_attributes=True)


# ------------------------------------------------------------------ auth
class RegisterRequest(BaseModel):
    name: str = Field(min_length=2, max_length=120)
    email: EmailStr
    password: str = Field(min_length=8, max_length=128)
    role: UserRole = UserRole.BUYER
    wallet_address: str | None = Field(default=None, pattern=ETH_ADDRESS)
    # supplied when role == SELLER
    business_name: str | None = Field(default=None, max_length=180)
    category: str | None = Field(default=None, max_length=80)

    @field_validator("role")
    @classmethod
    def no_self_service_admin(cls, v: UserRole) -> UserRole:
        if v == UserRole.ADMIN:
            raise ValueError("ADMIN accounts cannot be self-registered")
        return v

    @model_validator(mode="after")
    def password_is_not_trivial(self) -> "RegisterRequest":
        validate_password_strength(self.password, email=str(self.email))
        return self


class LoginRequest(BaseModel):
    email: EmailStr
    password: str = Field(min_length=1, max_length=128)


class UserOut(ORMModel):
    id: int
    name: str
    email: str
    role: UserRole
    wallet_address: str | None
    created_at: datetime


class TokenResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"
    user: UserOut
    seller_id: int | None = None


class WalletUpdate(BaseModel):
    """Linking a wallet requires PROOF of control, not just a claim.

    The client signs the server-issued challenge with the wallet's private key
    (EIP-191 personal_sign). Without this, any account could claim any address -
    including a seller's - and receive that address's on-chain trust updates.
    """

    wallet_address: str = Field(pattern=ETH_ADDRESS)
    signature: str = Field(pattern=r"^0x[a-fA-F0-9]{130}$")


class WalletChallengeOut(BaseModel):
    message: str
    expires_in_seconds: int


# --------------------------------------------------------------- sellers
class SellerCreate(BaseModel):
    business_name: str = Field(min_length=2, max_length=180)
    category: str = Field(min_length=2, max_length=80)
    description: str | None = Field(default=None, max_length=2000)


class SellerUpdate(BaseModel):
    business_name: str | None = Field(default=None, min_length=2, max_length=180)
    category: str | None = Field(default=None, min_length=2, max_length=80)
    description: str | None = Field(default=None, max_length=2000)


class SellerOut(ORMModel):
    id: int
    user_id: int
    business_name: str
    category: str
    description: str | None
    verification_status: VerificationStatus
    trust_score: float
    onchain_registered: bool
    created_at: datetime
    is_demo: bool = False
    source_type: SourceType = SourceType.DEMO
    source_name: str | None = None
    source_id: str | None = None
    source_url: str | None = None
    source_license: str | None = None



# ----------------------------------------------------------- provenance
class ProvenanceOut(BaseModel):
    """Where a record came from. Present on every record representing the
    world, so a viewer never has to guess whether something is real."""

    source_type: SourceType
    source_name: str | None = None
    source_id: str | None = None
    source_url: str | None = None
    source_license: str | None = None
    retrieved_at: datetime | None = None
    is_demo: bool = False


class DataSourceOut(ORMModel):
    id: int
    name: str
    provider: str
    source_type: SourceType
    url: str
    license_name: str
    license_url: str | None
    citation: str | None
    retrieved_at: datetime
    file_sha256: str | None
    file_bytes: int | None
    rows_in_source: int | None
    rows_ingested: int | None
    component: str
    preprocessing: str | None
    limitations: str | None
    is_live: bool


class SellerPerformanceOut(ORMModel):
    """Observed behaviour from a dataset - explicitly NOT this marketplace's
    own orders."""

    delivered_orders: int
    cancelled_orders: int
    late_deliveries: int
    total_orders: int
    average_review_score: float | None
    review_count: int
    low_review_count: int
    observation_start: datetime | None
    observation_end: datetime | None
    source_name: str
    source_url: str | None

# -------------------------------------------------------------- products
class ProductCreate(BaseModel):
    name: str = Field(min_length=2, max_length=200)
    description: str = Field(default="", max_length=4000)
    category: str = Field(min_length=2, max_length=80)
    price: float = Field(gt=0, le=10_000_000)
    stock: int = Field(ge=0, le=1_000_000)
    image_url: str | None = Field(default=None, max_length=500)


class ProductUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=2, max_length=200)
    description: str | None = Field(default=None, max_length=4000)
    category: str | None = Field(default=None, min_length=2, max_length=80)
    price: float | None = Field(default=None, gt=0, le=10_000_000)
    stock: int | None = Field(default=None, ge=0, le=1_000_000)
    image_url: str | None = Field(default=None, max_length=500)
    is_active: bool | None = None


class ProductOut(ORMModel):
    id: int
    seller_id: int
    name: str
    description: str
    category: str
    price: float
    currency: str = "INR"
    stock: int
    rating: float
    rating_count: int
    image_url: str | None
    is_active: bool
    created_at: datetime
    # joined seller context
    seller_name: str | None = None
    seller_trust_score: float | None = None
    seller_verified: bool | None = None
    # Whether this seller can actually be paid on chain. The escrow contract
    # takes the seller's address as an argument, so a seller with no linked
    # wallet cannot receive an escrowed payment. Most sellers here are imported
    # dataset participants who have none - inventing addresses for them would
    # have been fabrication - so the interface says so before an order is
    # placed rather than after.
    seller_accepts_escrow: bool = False
    # provenance, carried through to the UI
    is_demo: bool = False
    source_type: SourceType = SourceType.DEMO
    source_name: str | None = None
    source_id: str | None = None
    source_url: str | None = None
    source_license: str | None = None


class ProductPage(BaseModel):
    items: list[ProductOut]
    total: int
    page: int
    page_size: int


# ---------------------------------------------------------------- orders
class OrderCreate(BaseModel):
    product_id: int = Field(gt=0)
    quantity: int = Field(default=1, gt=0, le=100)
    shipping_name: str | None = Field(default=None, max_length=120)
    shipping_address: str | None = Field(default=None, max_length=400)
    shipping_city: str | None = Field(default=None, max_length=80)
    shipping_postcode: str | None = Field(default=None, max_length=16)


class FraudAssessment(BaseModel):
    """The risk gate's verdict on one order.

    `risk_probability` is the model's estimate that the order will NOT
    complete. It is not a fraud probability - the model was trained on real
    delivery outcomes, and the dataset behind it carries no fraud label.
    """

    risk_probability: float
    decision: str            # HOLD | REVIEW | ALLOW
    risk_level: RiskLevel
    predicts: str
    model_version: str
    reasons: list[str] = []


class OrderOut(ORMModel):
    id: int
    buyer_id: int
    seller_id: int
    product_id: int
    quantity: int
    amount: float
    currency: str = "INR"
    status: OrderStatus
    fraud_score: float | None
    risk_level: RiskLevel | None
    blockchain_tx_hash: str | None
    escrow_order_id: int | None
    shipping_name: str | None = None
    shipping_address: str | None = None
    shipping_city: str | None = None
    shipping_postcode: str | None = None
    created_at: datetime
    product_name: str | None = None
    seller_name: str | None = None
    buyer_name: str | None = None
    seller_trust_score: float | None = None


class OrderCreateResponse(BaseModel):
    order: OrderOut
    fraud: FraudAssessment
    approved: bool
    message: str
    escrow: dict | None = None


# ---------------------------------------------------------- fraud module
class FraudPredictRequest(BaseModel):
    """An order described the way the order-risk model was trained to see it.

    Every field is something knowable at the moment an order is placed. There
    is deliberately no field for anything learned afterwards - a delivery date,
    a review, a final status - because a model given those would be reading the
    answer rather than predicting it.
    """

    order_value: float = Field(gt=0, description="total value of the order")
    item_count: int = Field(default=1, ge=1, le=1000)
    avg_item_price: float = Field(gt=0)
    hour_of_day: int = Field(default=12, ge=0, le=23)
    day_of_week: int = Field(default=2, ge=0, le=6)
    seller_prior_orders: int = Field(
        default=0, ge=0, description="orders this seller handled before this one"
    )
    seller_prior_failure_rate: float = Field(
        default=0.0, ge=0, le=1,
        description="share of those orders that did not complete, Bayesian-damped",
    )
    category_prior_failure_rate: float = Field(default=0.0, ge=0, le=1)
    category_mean_price: float = Field(
        default=0.0, ge=0, description="average item price in this category; 0 if unknown"
    )
    buyer_prior_orders: int = Field(default=0, ge=0)


class FraudPredictResponse(BaseModel):
    risk_probability: float
    decision: str            # HOLD | REVIEW | ALLOW
    risk_level: RiskLevel
    predicts: str
    model_version: str
    threshold_high: float
    threshold_medium: float
    reasons: list[str] = []


# ------------------------------------------------------- recommendations
class RecommendationItem(BaseModel):
    product_id: int
    product_name: str
    category: str
    price: float
    currency: str = "INR"
    rating: float
    image_url: str | None
    seller_id: int
    seller_name: str
    seller_trust_score: float
    recommendation_score: float
    matching_score: float
    reason: str
    components: dict[str, float] = {}


class RecommendationResponse(BaseModel):
    user_id: int
    strategy: str
    generated_at: datetime
    items: list[RecommendationItem]


class RecommendationFeedback(BaseModel):
    product_id: int
    event: str = Field(pattern="^(click|purchase)$")
    strategy: str = "hybrid"


# ----------------------------------------------------------------- trust
class TrustBreakdown(BaseModel):
    transaction_component: float
    rating_component: float
    verification_component: float
    dispute_component: float
    fraud_component: float
    raw_total: float
    final_score: float


class TrustScoreOut(BaseModel):
    seller_id: int
    business_name: str
    score: float
    successful_transactions: int
    cancelled_transactions: int
    disputes: int
    disputes_lost: int
    fraud_flags: int
    average_rating: float
    verification_status: VerificationStatus
    breakdown: TrustBreakdown
    onchain_score: int | None
    onchain_tx_hash: str | None
    onchain_verified: bool
    updated_at: datetime
    # Where this seller's counters come from. A dataset participant's counters
    # are observed behaviour from a public dataset; a live seller's counters are
    # this marketplace's own orders. The two must never look identical.
    source_type: SourceType = SourceType.DEMO
    source_name: str | None = None
    source_url: str | None = None
    source_license: str | None = None
    is_demo: bool = False
    performance: SellerPerformanceOut | None = None


# ------------------------------------------------------------ blockchain
class RecordTransactionRequest(BaseModel):
    order_id: int = Field(gt=0)
    tx_hash: str = Field(pattern=r"^0x[a-fA-F0-9]{64}$")
    escrow_order_id: int | None = None


class BlockchainTransactionOut(BaseModel):
    order_id: int | None
    tx_hash: str
    status: str
    block_number: int | None
    contract_address: str | None
    network: str
    chain_id: int
    gas_used: int | None
    processing_seconds: float | None
    timestamp: datetime | None
    explorer_url: str | None


class BlockchainStatus(BaseModel):
    connected: bool
    network: str
    chain_id: int | None
    rpc_url_configured: bool
    latest_block: int | None
    trust_registry_address: str | None
    escrow_address: str | None
    explorer_trust_registry: str | None
    explorer_escrow: str | None
    backend_signer: str | None
    # can_write is False when the node is reachable but no backend signer is
    # configured: the app can READ the chain but cannot publish trust scores or
    # execute dispute outcomes. signer_error explains why, in plain words.
    can_write: bool = False
    signer_error: str | None = None
    selectors: dict[str, str] = {}
    message: str


# -------------------------------------------------------------- disputes
class DisputeCreate(BaseModel):
    order_id: int = Field(gt=0)
    reason: str = Field(min_length=3, max_length=80)
    evidence: str = Field(default="", max_length=4000)


class DisputeOut(ORMModel):
    id: int
    order_id: int
    buyer_id: int
    seller_id: int
    reason: str
    evidence: str
    evidence_hash: str | None
    status: DisputeStatus
    resolution: DisputeResolution | None
    resolution_reason: str | None
    decided_by: str | None
    onchain_tx_hash: str | None
    seller_response: str | None = None
    seller_response_hash: str | None = None
    seller_responded_at: datetime | None = None
    created_at: datetime
    resolved_at: datetime | None
    order_amount: float | None = None
    order_currency: str | None = None
    buyer_name: str | None = None
    seller_name: str | None = None


class DisputeRespondRequest(BaseModel):
    """A seller's answer to a dispute raised against them."""

    response: str = Field(min_length=10, max_length=4000)


class DisputeResolveRequest(BaseModel):
    resolution: DisputeResolution
    note: str = Field(default="", max_length=2000)


# ------------------------------------------------------------- analytics
class InteractionCreate(BaseModel):
    product_id: int | None = None
    interaction_type: InteractionType
    query: str | None = Field(default=None, max_length=200)


class TransactionOut(ORMModel):
    id: int
    order_id: int
    buyer_id: int
    seller_id: int
    amount: float
    transaction_status: TransactionStatus
    fraud_score: float | None
    blockchain_hash: str | None
    block_number: int | None
    network: str | None
    processing_seconds: float | None
    created_at: datetime
