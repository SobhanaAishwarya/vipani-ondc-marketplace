"""Authentication / authorisation dependencies (role-based access control)."""
from __future__ import annotations

from fastapi import Depends, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy.orm import Session

from app.auth.security import decode_access_token
from app.database.session import get_db
from app.models.models import Seller, User, UserRole

bearer_scheme = HTTPBearer(auto_error=False)

CREDENTIALS_ERROR = HTTPException(
    status_code=status.HTTP_401_UNAUTHORIZED,
    detail="Not authenticated",
    headers={"WWW-Authenticate": "Bearer"},
)


def get_current_user(
    creds: HTTPAuthorizationCredentials | None = Depends(bearer_scheme),
    db: Session = Depends(get_db),
) -> User:
    if creds is None or not creds.credentials:
        raise CREDENTIALS_ERROR
    claims = decode_access_token(creds.credentials)
    if not claims or "sub" not in claims:
        raise CREDENTIALS_ERROR
    user = db.get(User, int(claims["sub"]))
    if user is None or not user.is_active:
        raise CREDENTIALS_ERROR
    return user


def require_roles(*roles: UserRole):
    """Dependency factory enforcing that the caller holds one of `roles`."""
    allowed = {r.value for r in roles}

    def _dep(user: User = Depends(get_current_user)) -> User:
        if user.role.value not in allowed:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=f"Requires role: {', '.join(sorted(allowed))}",
            )
        return user

    return _dep


require_buyer = require_roles(UserRole.BUYER)
require_seller = require_roles(UserRole.SELLER)
require_admin = require_roles(UserRole.ADMIN)
require_seller_or_admin = require_roles(UserRole.SELLER, UserRole.ADMIN)


def get_current_seller(
    user: User = Depends(require_seller), db: Session = Depends(get_db)
) -> Seller:
    seller = db.query(Seller).filter(Seller.user_id == user.id).first()
    if seller is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Seller profile not found. Create your seller profile first.",
        )
    return seller
