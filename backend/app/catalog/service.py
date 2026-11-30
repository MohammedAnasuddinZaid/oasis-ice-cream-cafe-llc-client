"""Catalogue queries. All prices come from the database, never from the AI."""

from __future__ import annotations

from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from backend.app.db.models.business import Business, BusinessSetting
from backend.app.db.models.catalog import Product, ProductVariant
from backend.app.errors import InvalidInput, NotFound


def get_business(
    db: Session, business_id: str | None = None, *, required: bool = True
) -> Business | None:
    stmt = select(Business).order_by(Business.created_at)
    if business_id:
        stmt = stmt.where(Business.id == business_id)
    business = db.scalars(stmt.limit(1)).first()
    if business is None and required:
        raise NotFound("No business is configured. Run the seed script first.")
    return business


def get_business_settings(db: Session, business_id: str) -> BusinessSetting:
    setting = db.scalar(select(BusinessSetting).where(BusinessSetting.business_id == business_id))
    if setting is None:
        raise NotFound("Business settings are missing")
    return setting


def list_products(
    db: Session,
    business_id: str,
    *,
    query: str = "",
    category: str | None = None,
    active_only: bool = True,
    limit: int = 30,
) -> list[Product]:
    stmt = select(Product).where(Product.business_id == business_id)
    if active_only:
        stmt = stmt.where(Product.active.is_(True))
    if category:
        stmt = stmt.where(Product.category.ilike(f"%{category}%"))
    if query.strip():
        like = f"%{query.strip()}%"
        stmt = stmt.where(
            or_(
                Product.name.ilike(like),
                Product.description.ilike(like),
                Product.category.ilike(like),
                Product.ingredients.ilike(like),
            )
        )
    return list(db.scalars(stmt.order_by(Product.name).limit(max(1, min(limit, 100)))).all())


def get_product(db: Session, product_id: str, business_id: str) -> Product:
    product = db.scalar(
        select(Product).where(Product.id == product_id, Product.business_id == business_id)
    )
    if product is None:
        raise NotFound("Product not found")
    return product


def list_variants(
    db: Session, product_id: str, business_id: str, *, active_only: bool = True
) -> list[ProductVariant]:
    product = get_product(db, product_id, business_id)
    stmt = select(ProductVariant).where(ProductVariant.product_id == product.id)
    if active_only:
        stmt = stmt.where(ProductVariant.active.is_(True))
    return list(db.scalars(stmt.order_by(ProductVariant.price_minor)).all())


def get_variant(db: Session, variant_id: str, business_id: str) -> tuple[ProductVariant, Product]:
    row = db.execute(
        select(ProductVariant, Product)
        .join(Product, Product.id == ProductVariant.product_id)
        .where(ProductVariant.id == variant_id, Product.business_id == business_id)
    ).first()
    if row is None:
        raise NotFound("Product variant not found")
    return row[0], row[1]


def check_availability(
    db: Session, variant_id: str, business_id: str, quantity: int = 1
) -> tuple[bool, str]:
    variant, product = get_variant(db, variant_id, business_id)
    if not product.active or not variant.active:
        return False, f"{product.name} ({variant.name}) is currently unavailable"
    if (
        variant.track_stock
        and variant.stock_quantity is not None
        and variant.stock_quantity < quantity
    ):
        return (
            False,
            f"Only {variant.stock_quantity} of {product.name} ({variant.name}) are available",
        )
    return True, ""


def format_money(minor: int, currency: str = "INR") -> str:
    symbol = {"INR": "₹", "USD": "$", "EUR": "€", "GBP": "£"}.get(currency, "")
    amount = minor / 100
    text = f"{amount:,.2f}".rstrip("0").rstrip(".")
    return f"{symbol}{text}" if symbol else f"{amount:,.2f} {currency}"


def product_summary(product: Product, variants: list[ProductVariant], currency: str) -> str:
    parts = [f"* {product.name}"]
    if product.description:
        parts.append(f"  {product.description}")
    if variants:
        options = ", ".join(
            f"{v.name}"
            + (f" ({v.size_label})" if v.size_label else "")
            + f" — {format_money(v.price_minor, currency)}"
            for v in variants
        )
        parts.append(f"  {options}")
    return "\n".join(parts)


def validate_image_url(
    url: str | None, *, allowed_prefixes: tuple[str, ...] = ("https://", "/media/")
) -> str | None:
    if url is None or url == "":
        return None
    if not url.startswith(allowed_prefixes):
        raise InvalidInput("Image URLs must use https or be uploaded through the dashboard")
    if "/../" in url or url.endswith("/.."):
        raise InvalidInput("Image URL contains an invalid path")
    return url
