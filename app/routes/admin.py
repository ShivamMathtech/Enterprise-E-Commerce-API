from decimal import Decimal
from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, selectinload
from app.database import get_db
from app.dependencies import require_roles
from app.models import (
    AuditLog, Coupon, InventoryStock, Order, OrderStatus, PaymentMethod,
    PaymentStatus, Product, ProductVariant, ReturnRequest, ReturnStatus,
    User, UserRole
)
from app.schemas import CouponCreate, CouponOut, DashboardOut, OrderOut, OrderStatusUpdate
from app.services import audit, finalize_paid_order, release_order_inventory

router = APIRouter(prefix="/admin", tags=["Administration"])


@router.get("/coupons", response_model=list[CouponOut])
def list_coupons(
    db: Session = Depends(get_db),
    _: User = Depends(require_roles(UserRole.ADMIN, UserRole.CATALOG_MANAGER)),
):
    return list(db.scalars(select(Coupon).order_by(Coupon.created_at.desc())))


@router.post("/coupons", response_model=CouponOut, status_code=201)
def create_coupon(
    payload: CouponCreate,
    db: Session = Depends(get_db),
    actor: User = Depends(require_roles(UserRole.ADMIN, UserRole.CATALOG_MANAGER)),
):
    if payload.discount_type.value == "percent" and payload.value > 100:
        raise HTTPException(status_code=400, detail="Percentage coupon cannot exceed 100")
    data = payload.model_dump()
    data["code"] = payload.code.upper()
    coupon = Coupon(**data)
    db.add(coupon)
    try:
        db.flush()
        audit(db, actor, "coupon.create", "coupon", coupon.id, coupon.code)
        db.commit()
        db.refresh(coupon)
        return coupon
    except IntegrityError:
        db.rollback()
        raise HTTPException(status_code=409, detail="Coupon code already exists")


@router.get("/orders", response_model=list[OrderOut])
def list_all_orders(
    order_status: OrderStatus | None = None,
    skip: int = Query(default=0, ge=0),
    limit: int = Query(default=50, ge=1, le=100),
    db: Session = Depends(get_db),
    _: User = Depends(require_roles(UserRole.ADMIN, UserRole.SUPPORT, UserRole.WAREHOUSE_MANAGER)),
):
    query = select(Order).options(selectinload(Order.items)).order_by(Order.created_at.desc())
    if order_status:
        query = query.where(Order.status == order_status)
    return list(db.scalars(query.offset(skip).limit(limit)))


@router.patch("/orders/{order_id}/status", response_model=OrderOut)
def update_order_status(
    order_id: int,
    payload: OrderStatusUpdate,
    db: Session = Depends(get_db),
    actor: User = Depends(require_roles(UserRole.ADMIN, UserRole.SUPPORT, UserRole.WAREHOUSE_MANAGER)),
):
    order = db.scalar(select(Order).options(selectinload(Order.items)).where(Order.id == order_id))
    if not order:
        raise HTTPException(status_code=404, detail="Order not found")
    transitions = {
        OrderStatus.PENDING_PAYMENT: {OrderStatus.CONFIRMED, OrderStatus.CANCELLED},
        OrderStatus.CONFIRMED: {OrderStatus.PROCESSING, OrderStatus.CANCELLED},
        OrderStatus.PROCESSING: {OrderStatus.PACKED, OrderStatus.CANCELLED},
        OrderStatus.PACKED: {OrderStatus.SHIPPED},
        OrderStatus.SHIPPED: {OrderStatus.DELIVERED},
        OrderStatus.DELIVERED: set(),
        OrderStatus.CANCELLED: set(),
    }
    if payload.status not in transitions[order.status]:
        raise HTTPException(status_code=409, detail=f"Invalid transition: {order.status.value} -> {payload.status.value}")
    if payload.status == OrderStatus.CANCELLED:
        release_order_inventory(db, order, actor)
        db.commit()
        return order
    if payload.status == OrderStatus.CONFIRMED and order.payment_method != PaymentMethod.COD and order.payment_status != PaymentStatus.SUCCEEDED:
        raise HTTPException(status_code=409, detail="Online payment must succeed before confirmation")
    if payload.status == OrderStatus.DELIVERED and order.payment_method == PaymentMethod.COD:
        finalize_paid_order(db, order, actor)
    order.status = payload.status
    audit(db, actor, "order.status.update", "order", order.id, payload.status.value)
    db.commit()
    return order


@router.get("/inventory/low-stock")
def low_stock(
    db: Session = Depends(get_db),
    _: User = Depends(require_roles(UserRole.ADMIN, UserRole.WAREHOUSE_MANAGER)),
):
    rows = db.execute(
        select(ProductVariant, InventoryStock, Product)
        .join(InventoryStock, InventoryStock.variant_id == ProductVariant.id)
        .join(Product, Product.id == ProductVariant.product_id)
        .where((InventoryStock.on_hand - InventoryStock.reserved) <= InventoryStock.reorder_level)
        .order_by((InventoryStock.on_hand - InventoryStock.reserved).asc())
    ).all()
    return [
        {
            "variant_id": variant.id,
            "sku": variant.sku,
            "product_name": product.name,
            "size": variant.size,
            "color": variant.color,
            "on_hand": stock.on_hand,
            "reserved": stock.reserved,
            "available": stock.available,
            "reorder_level": stock.reorder_level,
        }
        for variant, stock, product in rows
    ]


@router.get("/dashboard", response_model=DashboardOut)
def dashboard(
    db: Session = Depends(get_db),
    _: User = Depends(require_roles(UserRole.ADMIN)),
):
    users = db.scalar(select(func.count(User.id))) or 0
    active_products = db.scalar(select(func.count(Product.id)).where(Product.is_active.is_(True))) or 0
    variants = db.scalar(select(func.count(ProductVariant.id))) or 0
    low_stock_variants = db.scalar(
        select(func.count(InventoryStock.id)).where((InventoryStock.on_hand - InventoryStock.reserved) <= InventoryStock.reorder_level)
    ) or 0
    total_orders = db.scalar(select(func.count(Order.id))) or 0
    delivered_orders = db.scalar(select(func.count(Order.id)).where(Order.status == OrderStatus.DELIVERED)) or 0
    revenue = db.scalar(
        select(func.coalesce(func.sum(Order.total), 0)).where(Order.payment_status == PaymentStatus.SUCCEEDED)
    ) or Decimal("0")
    pending_returns = db.scalar(
        select(func.count(ReturnRequest.id)).where(ReturnRequest.status.in_([ReturnStatus.REQUESTED, ReturnStatus.APPROVED, ReturnStatus.RECEIVED]))
    ) or 0
    return DashboardOut(
        users=users,
        active_products=active_products,
        variants=variants,
        low_stock_variants=low_stock_variants,
        total_orders=total_orders,
        delivered_orders=delivered_orders,
        gross_revenue=revenue,
        pending_returns=pending_returns,
    )


@router.get("/audit-logs")
def audit_logs(
    limit: int = Query(default=100, ge=1, le=500),
    db: Session = Depends(get_db),
    _: User = Depends(require_roles(UserRole.ADMIN)),
):
    logs = db.scalars(select(AuditLog).order_by(AuditLog.created_at.desc()).limit(limit))
    return [
        {
            "id": log.id,
            "actor_id": log.actor_id,
            "action": log.action,
            "entity_type": log.entity_type,
            "entity_id": log.entity_id,
            "detail": log.detail,
            "created_at": log.created_at,
        }
        for log in logs
    ]
