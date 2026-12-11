"""Authentication and account routes."""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Request, status
from sqlalchemy.orm import Session

from app.auth.deps import get_current_user
from app.auth.ratelimit import clear_on_success, enforce
from app.auth.security import create_access_token, hash_password, verify_password
from app.auth.wallet_challenge import issue_challenge, verify_challenge
from app.config import settings
from app.database.session import get_db
from app.models.models import Seller, TrustScore, User, UserRole
from app.schemas.schemas import (
    LoginRequest,
    RegisterRequest,
    TokenResponse,
    UserOut,
    WalletChallengeOut,
    WalletUpdate,
)
from app.services.trust_service import NEUTRAL_START

router = APIRouter(prefix="/api/auth", tags=["auth"])


@router.post("/register", response_model=TokenResponse, status_code=status.HTTP_201_CREATED)
def register(
    payload: RegisterRequest, request: Request, db: Session = Depends(get_db)
) -> TokenResponse:
    enforce(request, "register", payload.email.lower())
    if db.query(User).filter(User.email == payload.email.lower()).first():
        raise HTTPException(status.HTTP_409_CONFLICT, "An account with this email already exists")

    # A wallet address may NOT be claimed at signup. Ownership is proved
    # separately through the signed challenge on PUT /api/auth/wallet -
    # otherwise an attacker could register with a seller's address and receive
    # that seller's on-chain trust updates.
    if payload.wallet_address:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_ENTITY,
            "Link your wallet after signing in, so ownership can be verified by signature.",
        )

    user = User(
        name=payload.name.strip(),
        email=payload.email.lower(),
        password=hash_password(payload.password),
        role=payload.role,
        wallet_address=None,
    )
    db.add(user)
    db.flush()

    seller_id = None
    if payload.role == UserRole.SELLER:
        if not payload.business_name or not payload.category:
            raise HTTPException(
                status.HTTP_422_UNPROCESSABLE_ENTITY,
                "business_name and category are required when registering as a SELLER",
            )
        seller = Seller(
            user_id=user.id,
            business_name=payload.business_name.strip(),
            category=payload.category.strip(),
            trust_score=NEUTRAL_START,
        )
        db.add(seller)
        db.flush()
        db.add(TrustScore(seller_id=seller.id, score=NEUTRAL_START))
        seller_id = seller.id

    db.commit()
    db.refresh(user)

    return TokenResponse(
        access_token=create_access_token(user.id, user.role.value),
        user=UserOut.model_validate(user),
        seller_id=seller_id,
    )


@router.post("/login", response_model=TokenResponse)
def login(
    payload: LoginRequest, request: Request, db: Session = Depends(get_db)
) -> TokenResponse:
    # Throttled per IP and per account: bcrypt alone slows guessing, it does
    # not stop it.
    enforce(request, "login", payload.email.lower())
    user = db.query(User).filter(User.email == payload.email.lower()).first()
    # The same message is returned whether the email or the password was wrong,
    # so the endpoint cannot be used to enumerate registered accounts.
    if user is None or not verify_password(payload.password, user.password):
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Invalid email or password")
    if not user.is_active:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "This account is disabled")

    clear_on_success(request, "login", payload.email.lower())
    seller = db.query(Seller).filter(Seller.user_id == user.id).first()
    return TokenResponse(
        access_token=create_access_token(user.id, user.role.value),
        user=UserOut.model_validate(user),
        seller_id=seller.id if seller else None,
    )


@router.get("/me", response_model=UserOut)
def me(user: User = Depends(get_current_user)) -> UserOut:
    return UserOut.model_validate(user)


@router.post("/wallet/challenge", response_model=WalletChallengeOut)
def wallet_challenge(user: User = Depends(get_current_user)) -> WalletChallengeOut:
    """Issue a one-time message for the wallet to sign.

    The message is bound to this account and expires quickly, so a signature
    captured from elsewhere cannot be replayed to link an address here.
    """
    return WalletChallengeOut(
        message=issue_challenge(user.id),
        expires_in_seconds=settings.WALLET_CHALLENGE_TTL_SECONDS,
    )


@router.put("/wallet", response_model=UserOut)
def link_wallet(
    payload: WalletUpdate,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> UserOut:
    """Attach a MetaMask address to the account, PROVING control of it.

    The caller signs the server's challenge with the wallet's private key and
    sends the signature. The server recovers the signing address from the
    signature and accepts the link only if it matches the claimed address.

    Only the public address is stored. The private key never leaves the user's
    wallet and this server has no mechanism to request it.
    """
    if not verify_challenge(user.id, payload.wallet_address, payload.signature):
        raise HTTPException(
            status.HTTP_401_UNAUTHORIZED,
            "Wallet ownership could not be verified. Request a new challenge and sign it "
            "with the wallet you are linking.",
        )

    taken = (
        db.query(User)
        .filter(User.wallet_address == payload.wallet_address, User.id != user.id)
        .first()
    )
    if taken:
        raise HTTPException(
            status.HTTP_409_CONFLICT, "That wallet address is linked to another account"
        )

    user.wallet_address = payload.wallet_address
    db.commit()
    db.refresh(user)

    # Registering the seller on chain requires a wallet, so do it now if this
    # user is a seller who has just linked one.
    seller = db.query(Seller).filter(Seller.user_id == user.id).first()
    if seller and not seller.onchain_registered:
        _register_seller_onchain(db, seller, user.wallet_address)

    return UserOut.model_validate(user)


def _register_seller_onchain(db: Session, seller: Seller, wallet: str) -> None:
    from web3 import Web3

    from app.blockchain.client import get_chain_client
    from app.models.models import ChainEventType

    client = get_chain_client()
    if not client.available:
        return
    profile_hash = Web3.keccak(
        text=f"seller:{seller.id}:{seller.business_name}:{seller.category}"
    )
    try:
        result = client.register_seller(wallet, profile_hash, int(round(seller.trust_score)))
    except Exception:  # pragma: no cover
        return
    if result:
        seller.onchain_registered = True
        client.persist_record(
            db,
            event_type=ChainEventType.SELLER_REGISTERED,
            result=result,
            seller_id=seller.id,
        )
        db.commit()
