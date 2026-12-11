"""Relational schema for the Blockchain-AI Enhanced ONDC marketplace.

Every table required by the assignment sheet (Section 5) is present, plus two
supporting tables (`blockchain_records`, `fraud_alerts`) that make the admin
dashboard and the blockchain-performance KPI measurable.
"""
from __future__ import annotations

import enum
from datetime import datetime, timezone

from sqlalchemy import (
    Boolean,
    DateTime,
    Enum,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database.session import Base


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


# --------------------------------------------------------------------------- #
# Enumerations
# --------------------------------------------------------------------------- #
class UserRole(str, enum.Enum):
    BUYER = "BUYER"
    SELLER = "SELLER"
    ADMIN = "ADMIN"


class VerificationStatus(str, enum.Enum):
    UNVERIFIED = "UNVERIFIED"
    PENDING = "PENDING"
    VERIFIED = "VERIFIED"


class OrderStatus(str, enum.Enum):
    CREATED = "CREATED"               # row written, fraud check not yet run
    FRAUD_FLAGGED = "FRAUD_FLAGGED"   # blocked by the AI gate, admin notified
    AWAITING_PAYMENT = "AWAITING_PAYMENT"  # approved, waiting for MetaMask
    CONFIRMED = "CONFIRMED"           # escrow funded + recorded on chain
    SHIPPED = "SHIPPED"
    DELIVERED = "DELIVERED"
    COMPLETED = "COMPLETED"           # buyer confirmed, funds released
    CANCELLED = "CANCELLED"
    DISPUTED = "DISPUTED"
    REFUNDED = "REFUNDED"


class TransactionStatus(str, enum.Enum):
    PENDING = "PENDING"
    SUBMITTED = "SUBMITTED"
    CONFIRMED = "CONFIRMED"
    FAILED = "FAILED"
    REFUNDED = "REFUNDED"


class RiskLevel(str, enum.Enum):
    LOW = "LOW"
    MEDIUM = "MEDIUM"
    HIGH = "HIGH"


class DisputeStatus(str, enum.Enum):
    OPEN = "OPEN"
    UNDER_REVIEW = "UNDER_REVIEW"
    RESOLVED = "RESOLVED"
    ESCALATED = "ESCALATED"


class DisputeResolution(str, enum.Enum):
    REFUND_BUYER = "REFUND_BUYER"
    RELEASE_SELLER = "RELEASE_SELLER"
    ESCALATE_ADMIN = "ESCALATE_ADMIN"
    PARTIAL_REFUND = "PARTIAL_REFUND"


class InteractionType(str, enum.Enum):
    VIEW = "VIEW"
    CLICK = "CLICK"
    SEARCH = "SEARCH"
    CART = "CART"
    PURCHASE = "PURCHASE"


class ChainEventType(str, enum.Enum):
    SELLER_REGISTERED = "SELLER_REGISTERED"
    TRANSACTION_RECORDED = "TRANSACTION_RECORDED"
    TRUST_SCORE_UPDATED = "TRUST_SCORE_UPDATED"
    DISPUTE_RECORDED = "DISPUTE_RECORDED"
    FRAUD_EVENT_RECORDED = "FRAUD_EVENT_RECORDED"
    ESCROW_CREATED = "ESCROW_CREATED"
    ESCROW_RELEASED = "ESCROW_RELEASED"
    ESCROW_REFUNDED = "ESCROW_REFUNDED"



# --------------------------------------------------------------------------- #
# Provenance
#
# Every record that represents something in the world must say where it came
# from. `is_demo` alone cannot distinguish "real data from a public dataset"
# from "a record this project invented", and the difference is the whole point
# of the data policy.
# --------------------------------------------------------------------------- #
class SourceType(str, enum.Enum):
    PUBLIC_DATASET = "PUBLIC_DATASET"   # a real, licensed, citable dataset
    OFFICIAL_API = "OFFICIAL_API"       # retrieved live from an authorised API
    LIVE_APP = "LIVE_APP"               # created by a real action in this app
    DEMO = "DEMO"                       # test scaffolding, clearly labelled
    BLOCKCHAIN = "BLOCKCHAIN"           # read from a chain, never invented


class ProvenanceMixin:
    """Where a row came from. Attached to every table holding world data."""

    source_type: Mapped[SourceType] = mapped_column(
        Enum(SourceType), default=SourceType.DEMO, nullable=False, index=True
    )
    # Human-readable dataset or API name, e.g. "UCI Online Retail II".
    source_name: Mapped[str | None] = mapped_column(String(120), nullable=True)
    # The identifier the SOURCE uses, so a row can be traced back to its origin
    # (a StockCode, an Olist seller_id, ...). Never a value we made up.
    source_id: Mapped[str | None] = mapped_column(String(120), nullable=True, index=True)
    source_url: Mapped[str | None] = mapped_column(String(400), nullable=True)
    source_license: Mapped[str | None] = mapped_column(String(120), nullable=True)
    retrieved_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)


class DataSource(Base):
    """One row per ingestion run - the audit trail for the data layer.

    Answers, for any dataset in the system: where it came from, under what
    licence, when it was fetched, how many rows survived cleaning, and the
    checksum of the exact file that was processed.
    """

    __tablename__ = "data_sources"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String(120), nullable=False, index=True)
    provider: Mapped[str] = mapped_column(String(180), nullable=False)
    source_type: Mapped[SourceType] = mapped_column(Enum(SourceType), nullable=False)
    url: Mapped[str] = mapped_column(String(400), nullable=False)
    license_name: Mapped[str] = mapped_column(String(160), nullable=False)
    license_url: Mapped[str | None] = mapped_column(String(400), nullable=True)
    citation: Mapped[str | None] = mapped_column(Text, nullable=True)
    retrieved_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, nullable=False)
    file_sha256: Mapped[str | None] = mapped_column(String(64), nullable=True)
    file_bytes: Mapped[int | None] = mapped_column(Integer, nullable=True)
    rows_in_source: Mapped[int | None] = mapped_column(Integer, nullable=True)
    rows_ingested: Mapped[int | None] = mapped_column(Integer, nullable=True)
    component: Mapped[str] = mapped_column(String(80), nullable=False)  # what it feeds
    preprocessing: Mapped[str | None] = mapped_column(Text, nullable=True)
    limitations: Mapped[str | None] = mapped_column(Text, nullable=True)
    is_live: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)


class SellerPerformance(Base):
    """Observed seller behaviour from a real dataset, kept separate from this
    marketplace's own orders.

    Olist's orders were placed by Olist's customers, not by this application's
    users. Importing them as marketplace orders would misrepresent them, so the
    facts that matter for trust scoring are recorded here instead, with their
    provenance, and the trust formula reads them alongside live activity.
    """

    __tablename__ = "seller_performance"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    seller_id: Mapped[int] = mapped_column(
        ForeignKey("sellers.id", ondelete="CASCADE"), unique=True, nullable=False, index=True
    )
    delivered_orders: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    cancelled_orders: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    late_deliveries: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    total_orders: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    average_review_score: Mapped[float | None] = mapped_column(Float, nullable=True)
    review_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    # 1-2 star reviews are the closest honest analogue to a dispute in this
    # dataset. Named for what it is; it is NOT a dispute record.
    low_review_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    observation_start: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    observation_end: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    source_name: Mapped[str] = mapped_column(String(120), nullable=False)
    source_url: Mapped[str | None] = mapped_column(String(400), nullable=True)
    retrieved_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, nullable=False)

    seller: Mapped["Seller"] = relationship()

# --------------------------------------------------------------------------- #
# Core tables
# --------------------------------------------------------------------------- #
class User(Base, ProvenanceMixin):
    __tablename__ = "users"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    email: Mapped[str] = mapped_column(String(180), unique=True, index=True, nullable=False)
    password: Mapped[str] = mapped_column(String(255), nullable=False)  # bcrypt hash
    role: Mapped[UserRole] = mapped_column(Enum(UserRole), default=UserRole.BUYER, nullable=False)
    # unique: one wallet belongs to one account. Without this the ownership
    # check on PUT /api/auth/wallet is a TOCTOU race with no DB backstop.
    wallet_address: Mapped[str | None] = mapped_column(
        String(42), unique=True, index=True, nullable=True
    )
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    is_demo: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, nullable=False)

    seller_profile: Mapped["Seller | None"] = relationship(
        back_populates="user", uselist=False, cascade="all, delete-orphan"
    )
    orders: Mapped[list["Order"]] = relationship(
        back_populates="buyer", foreign_keys="Order.buyer_id"
    )
    interactions: Mapped[list["UserInteraction"]] = relationship(back_populates="buyer")


class Seller(Base, ProvenanceMixin):
    __tablename__ = "sellers"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), unique=True, nullable=False
    )
    business_name: Mapped[str] = mapped_column(String(180), nullable=False)
    category: Mapped[str] = mapped_column(String(80), nullable=False, index=True)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    verification_status: Mapped[VerificationStatus] = mapped_column(
        Enum(VerificationStatus), default=VerificationStatus.UNVERIFIED, nullable=False
    )
    # Denormalised mirror of TrustScore.score for fast catalog queries.
    trust_score: Mapped[float] = mapped_column(Float, default=50.0, nullable=False)
    onchain_registered: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    is_demo: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, nullable=False)

    user: Mapped[User] = relationship(back_populates="seller_profile")
    products: Mapped[list["Product"]] = relationship(
        back_populates="seller", cascade="all, delete-orphan"
    )
    trust: Mapped["TrustScore | None"] = relationship(
        back_populates="seller", uselist=False, cascade="all, delete-orphan"
    )


class Product(Base, ProvenanceMixin):
    __tablename__ = "products"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    seller_id: Mapped[int] = mapped_column(
        ForeignKey("sellers.id", ondelete="CASCADE"), nullable=False, index=True
    )
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    description: Mapped[str] = mapped_column(Text, default="", nullable=False)
    category: Mapped[str] = mapped_column(String(80), nullable=False, index=True)
    price: Mapped[float] = mapped_column(Float, nullable=False)
    # An imported price is the price in the source dataset's own currency. It is
    # stored and displayed in that currency: converting it would require an
    # exchange rate for a date in 2011 or 2018 that this project does not have,
    # and printing a Brazilian real figure behind a rupee sign would be a
    # misrepresentation of the source.
    currency: Mapped[str] = mapped_column(String(3), default="INR", nullable=False)
    stock: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    rating: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    rating_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    image_url: Mapped[str | None] = mapped_column(String(500), nullable=True)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    is_demo: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, nullable=False)

    seller: Mapped[Seller] = relationship(back_populates="products")


class Order(Base):
    __tablename__ = "orders"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    buyer_id: Mapped[int] = mapped_column(ForeignKey("users.id"), nullable=False, index=True)
    seller_id: Mapped[int] = mapped_column(ForeignKey("sellers.id"), nullable=False, index=True)
    product_id: Mapped[int] = mapped_column(ForeignKey("products.id"), nullable=False, index=True)
    quantity: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    amount: Mapped[float] = mapped_column(Float, nullable=False)
    # Carried from the product, so an order placed against an imported
    # catalogue item keeps that item's own currency instead of silently
    # becoming rupees.
    currency: Mapped[str] = mapped_column(String(3), default="INR", nullable=False)
    status: Mapped[OrderStatus] = mapped_column(
        Enum(OrderStatus), default=OrderStatus.CREATED, nullable=False, index=True
    )
    fraud_score: Mapped[float | None] = mapped_column(Float, nullable=True)
    risk_level: Mapped[RiskLevel | None] = mapped_column(Enum(RiskLevel), nullable=True)
    blockchain_tx_hash: Mapped[str | None] = mapped_column(String(80), nullable=True, index=True)
    escrow_order_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    # The delivery address the buyer gave at checkout. Kept on the order
    # because a checkout that asks for an address and then discards it is
    # asking for something it does not use.
    shipping_name: Mapped[str | None] = mapped_column(String(120), nullable=True)
    shipping_address: Mapped[str | None] = mapped_column(String(400), nullable=True)
    shipping_city: Mapped[str | None] = mapped_column(String(80), nullable=True)
    shipping_postcode: Mapped[str | None] = mapped_column(String(16), nullable=True)
    payment_method: Mapped[str] = mapped_column(String(40), default="CRYPTO_ESCROW")
    is_demo: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, default=utcnow, onupdate=utcnow, nullable=False
    )

    buyer: Mapped[User] = relationship(back_populates="orders", foreign_keys=[buyer_id])
    seller: Mapped[Seller] = relationship()
    product: Mapped[Product] = relationship()
    transaction: Mapped["Transaction | None"] = relationship(
        back_populates="order", uselist=False, cascade="all, delete-orphan"
    )
    dispute: Mapped["Dispute | None"] = relationship(
        back_populates="order", uselist=False, cascade="all, delete-orphan"
    )


class Transaction(Base):
    __tablename__ = "transactions"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    order_id: Mapped[int] = mapped_column(
        ForeignKey("orders.id", ondelete="CASCADE"), unique=True, nullable=False
    )
    buyer_id: Mapped[int] = mapped_column(ForeignKey("users.id"), nullable=False)
    seller_id: Mapped[int] = mapped_column(ForeignKey("sellers.id"), nullable=False)
    amount: Mapped[float] = mapped_column(Float, nullable=False)
    transaction_status: Mapped[TransactionStatus] = mapped_column(
        Enum(TransactionStatus), default=TransactionStatus.PENDING, nullable=False
    )
    fraud_score: Mapped[float | None] = mapped_column(Float, nullable=True)
    blockchain_hash: Mapped[str | None] = mapped_column(String(80), nullable=True, index=True)
    block_number: Mapped[int | None] = mapped_column(Integer, nullable=True)
    network: Mapped[str | None] = mapped_column(String(40), nullable=True)
    contract_address: Mapped[str | None] = mapped_column(String(42), nullable=True)
    gas_used: Mapped[int | None] = mapped_column(Integer, nullable=True)
    # Measured wall-clock seconds from submission to receipt (KPI 4).
    processing_seconds: Mapped[float | None] = mapped_column(Float, nullable=True)
    is_demo: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, nullable=False)

    order: Mapped[Order] = relationship(back_populates="transaction")


class TrustScore(Base):
    __tablename__ = "trust_scores"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    seller_id: Mapped[int] = mapped_column(
        ForeignKey("sellers.id", ondelete="CASCADE"), unique=True, nullable=False
    )
    score: Mapped[float] = mapped_column(Float, default=50.0, nullable=False)
    successful_transactions: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    cancelled_transactions: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    disputes: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    disputes_lost: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    fraud_flags: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    average_rating: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    onchain_score: Mapped[int | None] = mapped_column(Integer, nullable=True)
    onchain_tx_hash: Mapped[str | None] = mapped_column(String(80), nullable=True)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, default=utcnow, onupdate=utcnow, nullable=False
    )

    seller: Mapped[Seller] = relationship(back_populates="trust")


class Dispute(Base):
    __tablename__ = "disputes"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    order_id: Mapped[int] = mapped_column(
        ForeignKey("orders.id", ondelete="CASCADE"), unique=True, nullable=False
    )
    buyer_id: Mapped[int] = mapped_column(ForeignKey("users.id"), nullable=False)
    seller_id: Mapped[int] = mapped_column(ForeignKey("sellers.id"), nullable=False)
    reason: Mapped[str] = mapped_column(String(80), nullable=False)
    evidence: Mapped[str] = mapped_column(Text, default="", nullable=False)
    evidence_hash: Mapped[str | None] = mapped_column(String(80), nullable=True)
    status: Mapped[DisputeStatus] = mapped_column(
        Enum(DisputeStatus), default=DisputeStatus.OPEN, nullable=False, index=True
    )
    resolution: Mapped[DisputeResolution | None] = mapped_column(
        Enum(DisputeResolution), nullable=True
    )
    resolution_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    decided_by: Mapped[str | None] = mapped_column(String(40), nullable=True)  # ENGINE | ADMIN
    # The seller's side of the story. A dispute decided on the buyer's account
    # alone is not a fair process, so the seller can answer and the decision
    # engine weighs both submissions against each other.
    seller_response: Mapped[str | None] = mapped_column(Text, nullable=True)
    seller_response_hash: Mapped[str | None] = mapped_column(String(80), nullable=True)
    seller_responded_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    onchain_tx_hash: Mapped[str | None] = mapped_column(String(80), nullable=True)
    is_demo: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, nullable=False)
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)

    order: Mapped[Order] = relationship(back_populates="dispute")


class UserInteraction(Base):
    __tablename__ = "user_interactions"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    buyer_id: Mapped[int] = mapped_column(ForeignKey("users.id"), nullable=False, index=True)
    product_id: Mapped[int | None] = mapped_column(
        ForeignKey("products.id"), nullable=True, index=True
    )
    interaction_type: Mapped[InteractionType] = mapped_column(
        Enum(InteractionType), nullable=False
    )
    query: Mapped[str | None] = mapped_column(String(200), nullable=True)
    is_demo: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    timestamp: Mapped[datetime] = mapped_column(DateTime, default=utcnow, nullable=False)

    buyer: Mapped[User] = relationship(back_populates="interactions")

    __table_args__ = (Index("ix_interaction_buyer_product", "buyer_id", "product_id"),)


class RecommendationEvent(Base):
    __tablename__ = "recommendation_events"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    buyer_id: Mapped[int] = mapped_column(ForeignKey("users.id"), nullable=False, index=True)
    product_id: Mapped[int] = mapped_column(ForeignKey("products.id"), nullable=False)
    strategy: Mapped[str] = mapped_column(String(40), default="hybrid", nullable=False, index=True)
    score: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    shown: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    clicked: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    purchased: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    is_demo: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    timestamp: Mapped[datetime] = mapped_column(DateTime, default=utcnow, nullable=False)


class FraudPrediction(Base):
    __tablename__ = "fraud_predictions"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    transaction_id: Mapped[int | None] = mapped_column(ForeignKey("transactions.id"), nullable=True)
    order_id: Mapped[int | None] = mapped_column(ForeignKey("orders.id"), nullable=True, index=True)
    fraud_probability: Mapped[float] = mapped_column(Float, nullable=False)
    prediction: Mapped[str] = mapped_column(String(20), nullable=False)  # FRAUD | LEGITIMATE
    risk_level: Mapped[RiskLevel] = mapped_column(Enum(RiskLevel), nullable=False)
    model_version: Mapped[str] = mapped_column(String(60), nullable=False)
    features_json: Mapped[str | None] = mapped_column(Text, nullable=True)
    is_demo: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    timestamp: Mapped[datetime] = mapped_column(DateTime, default=utcnow, nullable=False)


# --------------------------------------------------------------------------- #
# Supporting tables (additions beyond the mandated minimum)
# --------------------------------------------------------------------------- #
class BlockchainRecord(Base):
    """One row per on-chain write. Source of truth for the < 30 s KPI."""

    __tablename__ = "blockchain_records"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    event_type: Mapped[ChainEventType] = mapped_column(Enum(ChainEventType), nullable=False)
    order_id: Mapped[int | None] = mapped_column(ForeignKey("orders.id"), nullable=True)
    seller_id: Mapped[int | None] = mapped_column(ForeignKey("sellers.id"), nullable=True)
    tx_hash: Mapped[str] = mapped_column(String(80), nullable=False, index=True)
    block_number: Mapped[int | None] = mapped_column(Integer, nullable=True)
    contract_address: Mapped[str | None] = mapped_column(String(42), nullable=True)
    network: Mapped[str] = mapped_column(String(40), nullable=False)
    gas_used: Mapped[int | None] = mapped_column(Integer, nullable=True)
    processing_seconds: Mapped[float | None] = mapped_column(Float, nullable=True)
    status: Mapped[str] = mapped_column(String(20), default="CONFIRMED", nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, nullable=False)

    __table_args__ = (UniqueConstraint("tx_hash", "event_type", name="uq_tx_event"),)


class FraudAlert(Base):
    """Admin notification queue raised when the AI gate blocks an order."""

    __tablename__ = "fraud_alerts"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    order_id: Mapped[int] = mapped_column(ForeignKey("orders.id"), nullable=False, index=True)
    buyer_id: Mapped[int] = mapped_column(ForeignKey("users.id"), nullable=False)
    seller_id: Mapped[int] = mapped_column(ForeignKey("sellers.id"), nullable=False)
    fraud_probability: Mapped[float] = mapped_column(Float, nullable=False)
    risk_level: Mapped[RiskLevel] = mapped_column(Enum(RiskLevel), nullable=False)
    message: Mapped[str] = mapped_column(Text, nullable=False)
    acknowledged: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    onchain_tx_hash: Mapped[str | None] = mapped_column(String(80), nullable=True)
    is_demo: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, nullable=False)
