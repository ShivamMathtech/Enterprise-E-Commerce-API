from datetime import datetime, timezone
from decimal import Decimal, ROUND_HALF_UP
from uuid import uuid4
from fastapi import HTTPException, status
from sqlalchemy import select
from sqlalchemy.orm import Session
from app.config import get_settings
from app.models import (
    Address, AuditLog, Cart, Coupon, DiscountType, InventoryMovement,
    InventoryMovementType, Order, OrderItem, OrderStatus, PaymentMethod,
    PaymentStatus, ProductVariant, User
)

settings = get_settings()
MONEY = Decimal("0.01")


def money(value: Decimal) -> Decimal:
    return value.quantize(MONEY, rounding=ROUND_HALF_UP)


def audit(db: Session, actor: User | None, action: str, entity_type: str, entity_id: str | int | None = None, detail: str | None = None) -> None:
    db.add(AuditLog(
        actor_id=actor.id if actor else None,
        action=action,
        entity_type=entity_type,
        entity_id=str(entity_id) if entity_id is not None else None,
        detail=detail,
    ))


def get_or_create_cart(db: Session, user_id: int) -> Cart:
    cart = db.scalar(select(Cart).where(Cart.user_id == user_id))
    if cart is None:
        cart = Cart(user_id=user_id)
        db.add(cart)
        db.flush()
    return cart


def coupon_discount(coupon: Coupon | None, subtotal: Decimal) -> Decimal:
    if not coupon:
        return Decimal("0")
    now = datetime.now(timezone.utc)
    start = coupon.starts_at
    end = coupon.ends_at
    if start and start.tzinfo is None:
        start = start.replace(tzinfo=timezone.utc)
    if end and end.tzinfo is None:
        end = end.replace(tzinfo=timezone.utc)
    if not coupon.is_active:
        raise HTTPException(status_code=400, detail="Coupon is inactive")
    if start and now < start:
        raise HTTPException(status_code=400, detail="Coupon is not active yet")
    if end and now > end:
        raise HTTPException(status_code=400, detail="Coupon has expired")
    if coupon.usage_limit is not None and coupon.used_count >= coupon.usage_limit:
        raise HTTPException(status_code=400, detail="Coupon usage limit reached")
    if subtotal < coupon.minimum_order:
        raise HTTPException(status_code=400, detail="Minimum order value not reached")
    if coupon.discount_type == DiscountType.PERCENT:
        discount = subtotal * coupon.value / Decimal("100")
    else:
        discount = coupon.value
    if coupon.maximum_discount is not None:
        discount = min(discount, coupon.maximum_discount)
    return money(min(discount, subtotal))


def reserve_cart_and_create_order(
    db: Session,
    user: User,
    address_id: int,
    payment_method: PaymentMethod,
    coupon: Coupon | None,
    notes: str | None,
    idempotency_key: str,
) -> Order:
    existing = db.scalar(select(Order).where(Order.user_id == user.id, Order.idempotency_key == idempotency_key))
    if existing:
        return existing
    cart = get_or_create_cart(db, user.id)
    if not cart.items:
        raise HTTPException(status_code=400, detail="Cart is empty")
    subtotal = Decimal("0")
    for cart_item in cart.items:
        variant = db.get(ProductVariant, cart_item.variant_id)
        if not variant or not variant.is_active or not variant.product.is_active:
            raise HTTPException(status_code=409, detail=f"Variant {cart_item.variant_id} is unavailable")
        if not variant.inventory or variant.inventory.available < cart_item.quantity:
            raise HTTPException(status_code=409, detail=f"Insufficient stock for SKU {variant.sku}")
        subtotal += variant.selling_price * cart_item.quantity
    subtotal = money(subtotal)
    discount = coupon_discount(coupon, subtotal)
    taxable = subtotal - discount
    tax = money(taxable * settings.tax_rate)
    shipping = Decimal("0") if taxable >= settings.free_shipping_threshold else settings.flat_shipping_fee
    total = money(taxable + tax + shipping)
    address = db.get(Address, address_id)
    if not address or address.user_id != user.id:
        raise HTTPException(status_code=400, detail="Shipping address does not belong to the user")
    address_snapshot = {
        "label": address.label,
        "recipient_name": address.recipient_name,
        "phone": address.phone,
        "line1": address.line1,
        "line2": address.line2,
        "city": address.city,
        "state": address.state,
        "postal_code": address.postal_code,
        "country": address.country,
    }
    order = Order(
        order_number=f"ORD-{datetime.now(timezone.utc):%Y%m%d}-{uuid4().hex[:8].upper()}",
        user_id=user.id,
        address_id=address_id,
        shipping_address_snapshot=address_snapshot,
        status=OrderStatus.CONFIRMED if payment_method == PaymentMethod.COD else OrderStatus.PENDING_PAYMENT,
        payment_status=PaymentStatus.PENDING,
        payment_method=payment_method,
        subtotal=subtotal,
        discount=discount,
        tax=tax,
        shipping_fee=shipping,
        total=total,
        coupon_code=coupon.code if coupon else None,
        idempotency_key=idempotency_key,
        notes=notes,
    )
    db.add(order)
    db.flush()
    for cart_item in list(cart.items):
        variant = db.get(ProductVariant, cart_item.variant_id)
        line_total = money(variant.selling_price * cart_item.quantity)
        variant.inventory.reserved += cart_item.quantity
        db.add(OrderItem(
            order_id=order.id,
            variant_id=variant.id,
            product_name=variant.product.name,
            sku=variant.sku,
            size=variant.size,
            color=variant.color,
            unit_price=variant.selling_price,
            quantity=cart_item.quantity,
            line_total=line_total,
        ))
        db.add(InventoryMovement(
            variant_id=variant.id,
            movement_type=InventoryMovementType.RESERVATION,
            quantity=cart_item.quantity,
            reference=order.order_number,
            created_by=user.id,
        ))
        db.delete(cart_item)
    if coupon:
        coupon.used_count += 1
    audit(db, user, "order.checkout", "order", order.id, order.order_number)
    return order


def finalize_paid_order(db: Session, order: Order, actor: User | None = None) -> None:
    for item in order.items:
        variant = db.get(ProductVariant, item.variant_id)
        if not variant or not variant.inventory:
            raise HTTPException(status_code=409, detail=f"Inventory missing for SKU {item.sku}")
        if variant.inventory.reserved < item.quantity or variant.inventory.on_hand < item.quantity:
            raise HTTPException(status_code=409, detail=f"Inventory reservation invalid for SKU {item.sku}")
        variant.inventory.reserved -= item.quantity
        variant.inventory.on_hand -= item.quantity
        db.add(InventoryMovement(
            variant_id=variant.id,
            movement_type=InventoryMovementType.SALE,
            quantity=-item.quantity,
            reference=order.order_number,
            created_by=actor.id if actor else None,
        ))
    order.payment_status = PaymentStatus.SUCCEEDED
    order.status = OrderStatus.CONFIRMED


def release_order_inventory(db: Session, order: Order, actor: User) -> None:
    paid = order.payment_status == PaymentStatus.SUCCEEDED
    for item in order.items:
        variant = db.get(ProductVariant, item.variant_id)
        if not variant or not variant.inventory:
            continue
        if paid:
            variant.inventory.on_hand += item.quantity
        else:
            variant.inventory.reserved = max(variant.inventory.reserved - item.quantity, 0)
        db.add(InventoryMovement(
            variant_id=variant.id,
            movement_type=InventoryMovementType.RETURN if paid else InventoryMovementType.RELEASE,
            quantity=item.quantity,
            reference=order.order_number,
            created_by=actor.id,
        ))
    order.status = OrderStatus.CANCELLED
    if paid:
        order.payment_status = PaymentStatus.REFUNDED
    audit(db, actor, "order.cancel", "order", order.id, order.order_number)
