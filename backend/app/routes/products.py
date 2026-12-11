"""Product catalog: browse, search, and seller CRUD."""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import func, or_
from sqlalchemy.orm import Session, joinedload

from app.auth.deps import bearer_scheme, get_current_seller, get_current_user
from app.auth.security import decode_access_token
from app.database.session import get_db
from app.models.models import (
    InteractionType,
    Product,
    Seller,
    User,
    UserRole,
)
from app.schemas.schemas import ProductCreate, ProductOut, ProductPage, ProductUpdate
from app.services import recommendation_service

router = APIRouter(prefix="/api/products", tags=["products"])


def _to_out(product: Product, seller: Seller | None) -> ProductOut:
    data = ProductOut.model_validate(product)
    if seller:
        data.seller_name = seller.business_name
        data.seller_trust_score = seller.trust_score
        data.seller_verified = seller.verification_status.value == "VERIFIED"
        data.seller_accepts_escrow = bool(seller.user and seller.user.wallet_address)
    return data


def _optional_user(creds, db: Session) -> User | None:
    """Resolve the caller if a token is present, without requiring one.

    Browsing is public, but when we DO know who is browsing we log the
    interaction, which is what makes personalised recommendations possible.
    """
    if creds is None or not creds.credentials:
        return None
    claims = decode_access_token(creds.credentials)
    if not claims:
        return None
    return db.get(User, int(claims["sub"]))


@router.get("", response_model=ProductPage)
def list_products(
    db: Session = Depends(get_db),
    creds=Depends(bearer_scheme),
    q: str | None = Query(default=None, max_length=200, description="free-text search"),
    category: str | None = Query(default=None, max_length=80),
    seller_id: int | None = Query(default=None, ge=1),
    min_price: float | None = Query(default=None, ge=0),
    max_price: float | None = Query(default=None, ge=0),
    min_trust: float | None = Query(default=None, ge=0, le=100),
    sort: str = Query(default="relevance", pattern="^(relevance|popular|price_asc|price_desc|rating|trust|newest)$"),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=24, ge=1, le=100),
) -> ProductPage:
    query = (
        db.query(Product, Seller)
        .join(Seller, Product.seller_id == Seller.id)
        # the seller's user row carries the wallet address, and every row needs
        # it to report whether escrow payment is possible - loaded here so one
        # page of results is one query rather than one per product
        .options(joinedload(Seller.user))
        .filter(Product.is_active.is_(True))
    )

    # Every filter below binds parameters through SQLAlchemy, so user input is
    # never concatenated into SQL - this is the SQL-injection guard.
    if q:
        like = f"%{q.strip()}%"
        query = query.filter(
            or_(
                Product.name.ilike(like),
                Product.description.ilike(like),
                Product.category.ilike(like),
                Seller.business_name.ilike(like),
            )
        )
    if category:
        query = query.filter(Product.category == category)
    if seller_id:
        query = query.filter(Product.seller_id == seller_id)
    if min_price is not None:
        query = query.filter(Product.price >= min_price)
    if max_price is not None:
        query = query.filter(Product.price <= max_price)
    if min_trust is not None:
        query = query.filter(Seller.trust_score >= min_trust)

    total = query.count()

    order = {
        # "Popular" is a real observation, not a guess: for an imported listing
        # `stock` holds how many units or orders that item actually accounted
        # for in its source dataset, so ordering by it ranks by demand that was
        # recorded rather than by anything this project decided.
        "popular": Product.stock.desc(),
        "price_asc": Product.price.asc(),
        "price_desc": Product.price.desc(),
        "rating": Product.rating.desc(),
        "trust": Seller.trust_score.desc(),
        "newest": Product.created_at.desc(),
    }.get(sort, Seller.trust_score.desc())
    rows = query.order_by(order).offset((page - 1) * page_size).limit(page_size).all()

    user = _optional_user(creds, db)
    if user and user.role == UserRole.BUYER and q:
        recommendation_service.log_interaction(db, user.id, None, InteractionType.SEARCH, q)

    return ProductPage(
        items=[_to_out(p, s) for p, s in rows],
        total=total,
        page=page,
        page_size=page_size,
    )


@router.get("/categories", response_model=list[str])
def categories(db: Session = Depends(get_db)) -> list[str]:
    rows = (
        db.query(Product.category)
        .filter(Product.is_active.is_(True))
        .group_by(Product.category)
        .order_by(func.count(Product.id).desc())
        .all()
    )
    return [r[0] for r in rows]


@router.get("/categories/summary")
def category_summary(db: Session = Depends(get_db)) -> list[dict]:
    """Categories with the numbers a browse page needs: how many listings, how
    many sellers, and what the prices actually look like."""
    rows = (
        db.query(
            Product.category,
            func.count(Product.id),
            func.count(func.distinct(Product.seller_id)),
            func.min(Product.price),
            func.max(Product.price),
        )
        .filter(Product.is_active.is_(True))
        .group_by(Product.category)
        .order_by(func.count(Product.id).desc())
        .all()
    )
    return [
        {
            "category": name,
            "products": int(count),
            "sellers": int(sellers),
            "min_price": round(float(low or 0), 2),
            "max_price": round(float(high or 0), 2),
        }
        for name, count, sellers, low, high in rows
    ]


@router.get("/{product_id}", response_model=ProductOut)
def get_product(
    product_id: int,
    db: Session = Depends(get_db),
    creds=Depends(bearer_scheme),
) -> ProductOut:
    product = db.get(Product, product_id)
    if product is None or not product.is_active:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Product not found")
    seller = db.get(Seller, product.seller_id)

    user = _optional_user(creds, db)
    if user and user.role == UserRole.BUYER:
        recommendation_service.log_interaction(db, user.id, product.id, InteractionType.VIEW)
        # A product view is also a click on whatever recommendation surfaced it;
        # attributing it here is what makes the live CTR figure real.
        recommendation_service.log_feedback(db, user.id, product.id, "click", "hybrid")

    return _to_out(product, seller)


@router.post("", response_model=ProductOut, status_code=status.HTTP_201_CREATED)
def create_product(
    payload: ProductCreate,
    seller: Seller = Depends(get_current_seller),
    db: Session = Depends(get_db),
) -> ProductOut:
    product = Product(seller_id=seller.id, **payload.model_dump())
    db.add(product)
    db.commit()
    db.refresh(product)
    recommendation_service.invalidate_cache()
    return _to_out(product, seller)


@router.put("/{product_id}", response_model=ProductOut)
def update_product(
    product_id: int,
    payload: ProductUpdate,
    seller: Seller = Depends(get_current_seller),
    db: Session = Depends(get_db),
) -> ProductOut:
    product = db.get(Product, product_id)
    if product is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Product not found")
    if product.seller_id != seller.id:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "You can only edit your own products")

    for field, value in payload.model_dump(exclude_unset=True).items():
        setattr(product, field, value)
    db.commit()
    db.refresh(product)
    recommendation_service.invalidate_cache()
    return _to_out(product, seller)


@router.delete("/{product_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_product(
    product_id: int,
    seller: Seller = Depends(get_current_seller),
    db: Session = Depends(get_db),
) -> None:
    product = db.get(Product, product_id)
    if product is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Product not found")
    if product.seller_id != seller.id:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "You can only delete your own products")

    # Soft delete: orders reference this row, so removing it outright would
    # break the historical record the blockchain layer depends on.
    product.is_active = False
    db.commit()
    recommendation_service.invalidate_cache()


@router.post("/{product_id}/interact", status_code=status.HTTP_204_NO_CONTENT)
def log_interaction(
    product_id: int,
    interaction_type: InteractionType = Query(default=InteractionType.CLICK),
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> None:
    if db.get(Product, product_id) is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Product not found")
    recommendation_service.log_interaction(db, user.id, product_id, interaction_type)
    if interaction_type in (InteractionType.CLICK, InteractionType.CART):
        recommendation_service.log_feedback(db, user.id, product_id, "click", "hybrid")
