from __future__ import annotations

from sqlalchemy.orm import Session

from backend.app.catalog.service import list_products
from backend.app.db.models.business import Business


def test_catalog_lists_seed_products(db: Session) -> None:
    business = db.query(Business).first()
    assert business is not None
    products = list_products(db, business.id, limit=100)
    names = {p.name for p in products}
    assert "Belgian Chocolate" in names
    assert "Mango Sorbet" in names
    assert len(products) >= 6
