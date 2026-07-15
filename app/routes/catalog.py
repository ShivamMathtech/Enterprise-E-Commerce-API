from decimal import Decimal
from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, selectinload
from app.database import get_db
from app.dependencies import require_roles
from app.models import (
    Brand, Category, Gender, InventoryMovement, InventoryMovementType,
    InventoryStock, Product, ProductVariant, User, UserRole
)
from app.schemas import (
    BrandCreate, BrandOut, BrandUpdate, CategoryCreate, CategoryOut,
    CategoryUpdate, InventoryAdjust, InventoryOut, ProductCreate, ProductOut,
    ProductUpdate, VariantCreate, VariantOut, VariantUpdate
)
from app.services import audit

router = APIRouter(prefix="/catalog", tags=["Catalog"])
manager_roles = (UserRole.ADMIN, UserRole.CATALOG_MANAGER)


@router.get("/categories", response_model=list[CategoryOut])
def list_categories(active_only: bool = True, db: Session = Depends(get_db)):
    query = select(Category).order_by(Category.name)
    if active_only:
        query = query.where(Category.is_active.is_(True))
    return list(db.scalars(query))


@router.post("/categories", response_model=CategoryOut, status_code=201)
def create_category(payload: CategoryCreate, db: Session = Depends(get_db), actor: User = Depends(require_roles(*manager_roles))):
    category = Category(**payload.model_dump())
    db.add(category)
    try:
        audit(db, actor, "category.create", "category", detail=payload.slug)
        db.commit()
        db.refresh(category)
        return category
    except IntegrityError:
        db.rollback()
        raise HTTPException(status_code=409, detail="Category name or slug already exists")


@router.patch("/categories/{category_id}", response_model=CategoryOut)
def update_category(category_id: int, payload: CategoryUpdate, db: Session = Depends(get_db), actor: User = Depends(require_roles(*manager_roles))):
    category = db.get(Category, category_id)
    if not category:
        raise HTTPException(status_code=404, detail="Category not found")
    for key, value in payload.model_dump(exclude_unset=True).items():
        setattr(category, key, value)
    audit(db, actor, "category.update", "category", category.id)
    try:
        db.commit()
        db.refresh(category)
        return category
    except IntegrityError:
        db.rollback()
        raise HTTPException(status_code=409, detail="Category name or slug already exists")


@router.get("/brands", response_model=list[BrandOut])
def list_brands(active_only: bool = True, db: Session = Depends(get_db)):
    query = select(Brand).order_by(Brand.name)
    if active_only:
        query = query.where(Brand.is_active.is_(True))
    return list(db.scalars(query))


@router.post("/brands", response_model=BrandOut, status_code=201)
def create_brand(payload: BrandCreate, db: Session = Depends(get_db), actor: User = Depends(require_roles(*manager_roles))):
    brand = Brand(**payload.model_dump())
    db.add(brand)
    try:
        audit(db, actor, "brand.create", "brand", detail=payload.slug)
        db.commit()
        db.refresh(brand)
        return brand
    except IntegrityError:
        db.rollback()
        raise HTTPException(status_code=409, detail="Brand name or slug already exists")


@router.patch("/brands/{brand_id}", response_model=BrandOut)
def update_brand(brand_id: int, payload: BrandUpdate, db: Session = Depends(get_db), actor: User = Depends(require_roles(*manager_roles))):
    brand = db.get(Brand, brand_id)
    if not brand:
        raise HTTPException(status_code=404, detail="Brand not found")
    for key, value in payload.model_dump(exclude_unset=True).items():
        setattr(brand, key, value)
    audit(db, actor, "brand.update", "brand", brand.id)
    try:
        db.commit()
        db.refresh(brand)
        return brand
    except IntegrityError:
        db.rollback()
        raise HTTPException(status_code=409, detail="Brand name or slug already exists")


@router.get("/products", response_model=list[ProductOut])
def list_products(
    q: str | None = None,
    category_id: int | None = None,
    brand_id: int | None = None,
    gender: Gender | None = None,
    size: str | None = None,
    color: str | None = None,
    min_price: Decimal | None = Query(default=None, ge=0),
    max_price: Decimal | None = Query(default=None, ge=0),
    featured: bool | None = None,
    skip: int = Query(default=0, ge=0),
    limit: int = Query(default=24, ge=1, le=100),
    db: Session = Depends(get_db),
):
    query = select(Product).options(
        selectinload(Product.variants).selectinload(ProductVariant.inventory)
    ).where(Product.is_active.is_(True))
    if q:
        pattern = f"%{q.strip()}%"
        query = query.where(or_(Product.name.ilike(pattern), Product.description.ilike(pattern)))
    if category_id:
        query = query.where(Product.category_id == category_id)
    if brand_id:
        query = query.where(Product.brand_id == brand_id)
    if gender:
        query = query.where(Product.gender == gender)
    if min_price is not None:
        query = query.where(Product.base_price >= min_price)
    if max_price is not None:
        query = query.where(Product.base_price <= max_price)
    if featured is not None:
        query = query.where(Product.is_featured == featured)
    if size or color:
        query = query.join(Product.variants)
        if size:
            query = query.where(ProductVariant.size == size)
        if color:
            query = query.where(ProductVariant.color.ilike(color))
        query = query.distinct()
    return list(db.scalars(query.order_by(Product.created_at.desc()).offset(skip).limit(limit)).unique())


@router.get("/products/{product_id}", response_model=ProductOut)
def get_product(product_id: int, db: Session = Depends(get_db)):
    product = db.scalar(
        select(Product)
        .options(selectinload(Product.variants).selectinload(ProductVariant.inventory))
        .where(Product.id == product_id, Product.is_active.is_(True))
    )
    if not product:
        raise HTTPException(status_code=404, detail="Product not found")
    return product


@router.post("/products", response_model=ProductOut, status_code=201)
def create_product(payload: ProductCreate, db: Session = Depends(get_db), actor: User = Depends(require_roles(*manager_roles))):
    if not db.get(Category, payload.category_id):
        raise HTTPException(status_code=400, detail="Category does not exist")
    if payload.brand_id and not db.get(Brand, payload.brand_id):
        raise HTTPException(status_code=400, detail="Brand does not exist")
    product = Product(**payload.model_dump())
    db.add(product)
    try:
        db.flush()
        audit(db, actor, "product.create", "product", product.id, product.slug)
        db.commit()
        db.refresh(product)
        return product
    except IntegrityError:
        db.rollback()
        raise HTTPException(status_code=409, detail="Product slug already exists")


@router.patch("/products/{product_id}", response_model=ProductOut)
def update_product(product_id: int, payload: ProductUpdate, db: Session = Depends(get_db), actor: User = Depends(require_roles(*manager_roles))):
    product = db.get(Product, product_id)
    if not product:
        raise HTTPException(status_code=404, detail="Product not found")
    changes = payload.model_dump(exclude_unset=True)
    if "category_id" in changes and not db.get(Category, changes["category_id"]):
        raise HTTPException(status_code=400, detail="Category does not exist")
    if changes.get("brand_id") and not db.get(Brand, changes["brand_id"]):
        raise HTTPException(status_code=400, detail="Brand does not exist")
    for key, value in changes.items():
        setattr(product, key, value)
    audit(db, actor, "product.update", "product", product.id)
    try:
        db.commit()
        db.refresh(product)
        return product
    except IntegrityError:
        db.rollback()
        raise HTTPException(status_code=409, detail="Product slug already exists")


@router.post("/products/{product_id}/variants", response_model=VariantOut, status_code=201)
def create_variant(product_id: int, payload: VariantCreate, db: Session = Depends(get_db), actor: User = Depends(require_roles(*manager_roles))):
    product = db.get(Product, product_id)
    if not product:
        raise HTTPException(status_code=404, detail="Product not found")
    data = payload.model_dump(exclude={"initial_stock", "reorder_level"})
    variant = ProductVariant(product_id=product_id, **data)
    db.add(variant)
    try:
        db.flush()
        stock = InventoryStock(variant_id=variant.id, on_hand=payload.initial_stock, reorder_level=payload.reorder_level)
        db.add(stock)
        if payload.initial_stock:
            db.add(InventoryMovement(
                variant_id=variant.id,
                movement_type=InventoryMovementType.STOCK_IN,
                quantity=payload.initial_stock,
                reference="INITIAL",
                created_by=actor.id,
            ))
        audit(db, actor, "variant.create", "variant", variant.id, variant.sku)
        db.commit()
        db.refresh(variant)
        return variant
    except IntegrityError:
        db.rollback()
        raise HTTPException(status_code=409, detail="SKU or barcode already exists")


@router.patch("/variants/{variant_id}", response_model=VariantOut)
def update_variant(variant_id: int, payload: VariantUpdate, db: Session = Depends(get_db), actor: User = Depends(require_roles(*manager_roles))):
    variant = db.get(ProductVariant, variant_id)
    if not variant:
        raise HTTPException(status_code=404, detail="Variant not found")
    for key, value in payload.model_dump(exclude_unset=True).items():
        setattr(variant, key, value)
    audit(db, actor, "variant.update", "variant", variant.id, variant.sku)
    try:
        db.commit()
        db.refresh(variant)
        return variant
    except IntegrityError:
        db.rollback()
        raise HTTPException(status_code=409, detail="Barcode already exists")


@router.post("/variants/{variant_id}/inventory", response_model=InventoryOut)
def adjust_inventory(
    variant_id: int,
    payload: InventoryAdjust,
    db: Session = Depends(get_db),
    actor: User = Depends(require_roles(UserRole.ADMIN, UserRole.WAREHOUSE_MANAGER)),
):
    variant = db.scalar(select(ProductVariant).options(selectinload(ProductVariant.inventory)).where(ProductVariant.id == variant_id))
    if not variant or not variant.inventory:
        raise HTTPException(status_code=404, detail="Variant inventory not found")
    new_quantity = variant.inventory.on_hand + payload.quantity_delta
    if new_quantity < variant.inventory.reserved or new_quantity < 0:
        raise HTTPException(status_code=409, detail="Adjustment would violate reserved inventory")
    variant.inventory.on_hand = new_quantity
    if payload.reorder_level is not None:
        variant.inventory.reorder_level = payload.reorder_level
    db.add(InventoryMovement(
        variant_id=variant.id,
        movement_type=InventoryMovementType.ADJUSTMENT,
        quantity=payload.quantity_delta,
        reference=payload.reference,
        note=payload.note,
        created_by=actor.id,
    ))
    audit(db, actor, "inventory.adjust", "variant", variant.id, str(payload.quantity_delta))
    db.commit()
    db.refresh(variant.inventory)
    return variant.inventory
