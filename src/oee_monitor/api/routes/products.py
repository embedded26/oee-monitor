"""Product master data (per-product ideal cycle time)."""

from fastapi import APIRouter, HTTPException, status
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from oee_monitor.api.deps import DbSession
from oee_monitor.db.models import Product
from oee_monitor.schemas import ProductCreate, ProductOut

router = APIRouter(prefix="/products", tags=["products"])


@router.post("", response_model=ProductOut, status_code=status.HTTP_201_CREATED)
def create_product(payload: ProductCreate, db: Session = DbSession):
    product = Product(**payload.model_dump())
    db.add(product)
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(status.HTTP_409_CONFLICT, "product code already exists") from exc
    db.refresh(product)
    return product


@router.get("", response_model=list[ProductOut])
def list_products(db: Session = DbSession):
    return db.execute(select(Product).order_by(Product.code)).scalars().all()


@router.get("/{product_id}", response_model=ProductOut)
def get_product(product_id: int, db: Session = DbSession):
    product = db.get(Product, product_id)
    if product is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "product not found")
    return product
