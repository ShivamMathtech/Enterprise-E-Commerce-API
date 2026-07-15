from datetime import datetime, timezone
from decimal import Decimal
from uuid import uuid4

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, selectinload

from app.database import get_db
from app.dependencies import current_user, require_roles
from app.models import (
    InventoryMovement,
    InventoryMovementType,
    Order,
    OrderStatus,
    PaymentMethod,
    PaymentStatus,
    ProductVariant,
    PurchaseOrder,
    PurchaseOrderItem,
    PurchaseOrderStatus,
    Shipment,
    ShipmentStatus,
    Supplier,
    User,
    UserRole,
)
from app.schemas import (
    PurchaseOrderCreate,
    PurchaseOrderOut,
    PurchaseOrderReceive,
    PurchaseOrderStatusUpdate,
    ShipmentCreate,
    ShipmentOut,
    ShipmentUpdate,
    SupplierCreate,
    SupplierOut,
    SupplierUpdate,
)
from app.services import audit, finalize_paid_order, money

router = APIRouter(prefix="/operations", tags=["Supply Chain & Fulfilment"])
warehouse_roles = (UserRole.ADMIN, UserRole.WAREHOUSE_MANAGER)
operations_roles = (UserRole.ADMIN, UserRole.WAREHOUSE_MANAGER, UserRole.SUPPORT)


@router.get("/suppliers", response_model=list[SupplierOut])
def list_suppliers(
    active_only: bool = True,
    skip: int = Query(default=0, ge=0),
    limit: int = Query(default=50, ge=1, le=100),
    db: Session = Depends(get_db),
    _: User = Depends(require_roles(*warehouse_roles)),
):
    query = select(Supplier).order_by(Supplier.name).offset(skip).limit(limit)
    if active_only:
        query = query.where(Supplier.is_active.is_(True))
    return list(db.scalars(query))


@router.post("/suppliers", response_model=SupplierOut, status_code=201)
def create_supplier(
    payload: SupplierCreate,
    db: Session = Depends(get_db),
    actor: User = Depends(require_roles(*warehouse_roles)),
):
    supplier = Supplier(**payload.model_dump())
    db.add(supplier)
    try:
        db.flush()
        audit(db, actor, "supplier.create", "supplier", supplier.id, supplier.name)
        db.commit()
        db.refresh(supplier)
        return supplier
    except IntegrityError:
        db.rollback()
        raise HTTPException(status_code=409, detail="Supplier name already exists")


@router.patch("/suppliers/{supplier_id}", response_model=SupplierOut)
def update_supplier(
    supplier_id: int,
    payload: SupplierUpdate,
    db: Session = Depends(get_db),
    actor: User = Depends(require_roles(*warehouse_roles)),
):
    supplier = db.get(Supplier, supplier_id)
    if not supplier:
        raise HTTPException(status_code=404, detail="Supplier not found")
    for key, value in payload.model_dump(exclude_unset=True).items():
        setattr(supplier, key, value)
    audit(db, actor, "supplier.update", "supplier", supplier.id)
    try:
        db.commit()
        db.refresh(supplier)
        return supplier
    except IntegrityError:
        db.rollback()
        raise HTTPException(status_code=409, detail="Supplier name already exists")


@router.get("/purchase-orders", response_model=list[PurchaseOrderOut])
def list_purchase_orders(
    status: PurchaseOrderStatus | None = None,
    skip: int = Query(default=0, ge=0),
    limit: int = Query(default=50, ge=1, le=100),
    db: Session = Depends(get_db),
    _: User = Depends(require_roles(*warehouse_roles)),
):
    query = (
        select(PurchaseOrder)
        .options(selectinload(PurchaseOrder.items))
        .order_by(PurchaseOrder.created_at.desc())
    )
    if status:
        query = query.where(PurchaseOrder.status == status)
    return list(db.scalars(query.offset(skip).limit(limit)))


@router.get("/purchase-orders/{purchase_order_id}", response_model=PurchaseOrderOut)
def get_purchase_order(
    purchase_order_id: int,
    db: Session = Depends(get_db),
    _: User = Depends(require_roles(*warehouse_roles)),
):
    po = db.scalar(
        select(PurchaseOrder)
        .options(selectinload(PurchaseOrder.items))
        .where(PurchaseOrder.id == purchase_order_id)
    )
    if not po:
        raise HTTPException(status_code=404, detail="Purchase order not found")
    return po


@router.post("/purchase-orders", response_model=PurchaseOrderOut, status_code=201)
def create_purchase_order(
    payload: PurchaseOrderCreate,
    db: Session = Depends(get_db),
    actor: User = Depends(require_roles(*warehouse_roles)),
):
    supplier = db.get(Supplier, payload.supplier_id)
    if not supplier or not supplier.is_active:
        raise HTTPException(status_code=400, detail="Active supplier not found")
    total = Decimal("0")
    validated: list[tuple[ProductVariant, object]] = []
    for item in payload.items:
        variant = db.get(ProductVariant, item.variant_id)
        if not variant or not variant.is_active:
            raise HTTPException(status_code=400, detail=f"Active variant {item.variant_id} not found")
        total += item.unit_cost * item.quantity
        validated.append((variant, item))
    po = PurchaseOrder(
        po_number=f"PO-{datetime.now(timezone.utc):%Y%m%d}-{uuid4().hex[:8].upper()}",
        supplier_id=payload.supplier_id,
        expected_at=payload.expected_at,
        notes=payload.notes,
        total_cost=money(total),
        created_by=actor.id,
    )
    db.add(po)
    db.flush()
    for _, item in validated:
        db.add(PurchaseOrderItem(
            purchase_order_id=po.id,
            variant_id=item.variant_id,
            quantity=item.quantity,
            unit_cost=item.unit_cost,
        ))
    audit(db, actor, "purchase_order.create", "purchase_order", po.id, po.po_number)
    db.commit()
    return db.scalar(
        select(PurchaseOrder)
        .options(selectinload(PurchaseOrder.items))
        .where(PurchaseOrder.id == po.id)
    )


@router.patch("/purchase-orders/{purchase_order_id}/status", response_model=PurchaseOrderOut)
def update_purchase_order_status(
    purchase_order_id: int,
    payload: PurchaseOrderStatusUpdate,
    db: Session = Depends(get_db),
    actor: User = Depends(require_roles(*warehouse_roles)),
):
    po = db.scalar(
        select(PurchaseOrder)
        .options(selectinload(PurchaseOrder.items))
        .where(PurchaseOrder.id == purchase_order_id)
    )
    if not po:
        raise HTTPException(status_code=404, detail="Purchase order not found")
    allowed = {
        PurchaseOrderStatus.DRAFT: {PurchaseOrderStatus.APPROVED, PurchaseOrderStatus.CANCELLED},
        PurchaseOrderStatus.APPROVED: {PurchaseOrderStatus.CANCELLED},
        PurchaseOrderStatus.PARTIALLY_RECEIVED: {PurchaseOrderStatus.CANCELLED},
        PurchaseOrderStatus.RECEIVED: set(),
        PurchaseOrderStatus.CANCELLED: set(),
    }
    if payload.status not in allowed[po.status]:
        raise HTTPException(status_code=409, detail=f"Invalid transition: {po.status.value} -> {payload.status.value}")
    po.status = payload.status
    audit(db, actor, "purchase_order.status", "purchase_order", po.id, payload.status.value)
    db.commit()
    return po


@router.post("/purchase-orders/{purchase_order_id}/receive", response_model=PurchaseOrderOut)
def receive_purchase_order(
    purchase_order_id: int,
    payload: PurchaseOrderReceive,
    db: Session = Depends(get_db),
    actor: User = Depends(require_roles(*warehouse_roles)),
):
    po = db.scalar(
        select(PurchaseOrder)
        .options(selectinload(PurchaseOrder.items).selectinload(PurchaseOrderItem.variant).selectinload(ProductVariant.inventory))
        .where(PurchaseOrder.id == purchase_order_id)
    )
    if not po:
        raise HTTPException(status_code=404, detail="Purchase order not found")
    if po.status not in {PurchaseOrderStatus.APPROVED, PurchaseOrderStatus.PARTIALLY_RECEIVED}:
        raise HTTPException(status_code=409, detail="Only approved purchase orders can be received")
    item_map = {item.id: item for item in po.items}
    for received in payload.items:
        item = item_map.get(received.item_id)
        if not item:
            raise HTTPException(status_code=400, detail=f"Purchase-order item {received.item_id} not found")
        remaining = item.quantity - item.received_quantity
        if received.quantity > remaining:
            raise HTTPException(status_code=409, detail=f"Receive quantity exceeds remaining quantity for item {item.id}")
        if not item.variant.inventory:
            raise HTTPException(status_code=409, detail=f"Inventory record missing for SKU {item.variant.sku}")
        item.received_quantity += received.quantity
        item.variant.inventory.on_hand += received.quantity
        db.add(InventoryMovement(
            variant_id=item.variant_id,
            movement_type=InventoryMovementType.STOCK_IN,
            quantity=received.quantity,
            reference=payload.reference or po.po_number,
            note=f"Purchase order receipt {po.po_number}",
            created_by=actor.id,
        ))
    po.status = (
        PurchaseOrderStatus.RECEIVED
        if all(item.received_quantity == item.quantity for item in po.items)
        else PurchaseOrderStatus.PARTIALLY_RECEIVED
    )
    audit(db, actor, "purchase_order.receive", "purchase_order", po.id, po.status.value)
    db.commit()
    return po


@router.get("/shipments", response_model=list[ShipmentOut])
def list_shipments(
    status: ShipmentStatus | None = None,
    skip: int = Query(default=0, ge=0),
    limit: int = Query(default=50, ge=1, le=100),
    db: Session = Depends(get_db),
    _: User = Depends(require_roles(*operations_roles)),
):
    query = select(Shipment).order_by(Shipment.created_at.desc())
    if status:
        query = query.where(Shipment.status == status)
    return list(db.scalars(query.offset(skip).limit(limit)))


@router.post("/shipments", response_model=ShipmentOut, status_code=201)
def create_shipment(
    payload: ShipmentCreate,
    db: Session = Depends(get_db),
    actor: User = Depends(require_roles(*operations_roles)),
):
    order = db.scalar(select(Order).options(selectinload(Order.items)).where(Order.id == payload.order_id))
    if not order:
        raise HTTPException(status_code=404, detail="Order not found")
    if order.status not in {OrderStatus.CONFIRMED, OrderStatus.PROCESSING, OrderStatus.PACKED}:
        raise HTTPException(status_code=409, detail="Order is not ready for shipment")
    shipment = Shipment(**payload.model_dump())
    db.add(shipment)
    order.status = OrderStatus.SHIPPED
    shipment.status = ShipmentStatus.IN_TRANSIT
    shipment.shipped_at = datetime.now(timezone.utc)
    audit(db, actor, "shipment.create", "shipment", None, payload.tracking_number)
    try:
        db.commit()
        db.refresh(shipment)
        return shipment
    except IntegrityError:
        db.rollback()
        raise HTTPException(status_code=409, detail="Order already has a shipment or tracking number already exists")


@router.get("/shipments/{shipment_id}", response_model=ShipmentOut)
def get_shipment(
    shipment_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(current_user),
):
    shipment = db.scalar(select(Shipment).join(Order).where(Shipment.id == shipment_id))
    if not shipment:
        raise HTTPException(status_code=404, detail="Shipment not found")
    if user.role == UserRole.CUSTOMER and shipment.order.user_id != user.id:
        raise HTTPException(status_code=404, detail="Shipment not found")
    return shipment


@router.get("/tracking/{tracking_number}", response_model=ShipmentOut)
def track_shipment(
    tracking_number: str,
    db: Session = Depends(get_db),
    user: User = Depends(current_user),
):
    shipment = db.scalar(select(Shipment).join(Order).where(Shipment.tracking_number == tracking_number))
    if not shipment:
        raise HTTPException(status_code=404, detail="Shipment not found")
    if user.role == UserRole.CUSTOMER and shipment.order.user_id != user.id:
        raise HTTPException(status_code=404, detail="Shipment not found")
    return shipment


@router.patch("/shipments/{shipment_id}", response_model=ShipmentOut)
def update_shipment(
    shipment_id: int,
    payload: ShipmentUpdate,
    db: Session = Depends(get_db),
    actor: User = Depends(require_roles(*operations_roles)),
):
    shipment = db.scalar(select(Shipment).options(selectinload(Shipment.order).selectinload(Order.items)).where(Shipment.id == shipment_id))
    if not shipment:
        raise HTTPException(status_code=404, detail="Shipment not found")
    shipment.status = payload.status
    if payload.tracking_url is not None:
        shipment.tracking_url = payload.tracking_url
    if payload.status == ShipmentStatus.DELIVERED:
        shipment.delivered_at = datetime.now(timezone.utc)
        if shipment.order.payment_method == PaymentMethod.COD and shipment.order.payment_status != PaymentStatus.SUCCEEDED:
            finalize_paid_order(db, shipment.order, actor)
        shipment.order.status = OrderStatus.DELIVERED
    elif payload.status == ShipmentStatus.OUT_FOR_DELIVERY:
        shipment.order.status = OrderStatus.SHIPPED
    audit(db, actor, "shipment.update", "shipment", shipment.id, payload.status.value)
    db.commit()
    db.refresh(shipment)
    return shipment
