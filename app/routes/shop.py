from decimal import Decimal
from uuid import uuid4
from fastapi import APIRouter, Depends, Header, HTTPException, Query
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, selectinload
from app.database import get_db
from app.dependencies import current_user, require_roles
from app.models import (
    Address, Cart, CartItem, Coupon, InventoryMovement, InventoryMovementType,
    Order, OrderItem, OrderStatus, Payment, PaymentMethod, PaymentStatus, Product,
    ProductVariant, ReturnRequest, ReturnStatus, Review, User, UserRole, WishlistItem
)
from app.schemas import (
    CartItemAdd, CartItemUpdate, CartLineOut, CartOut, CheckoutRequest,
    CouponResult, CouponValidation, Message, OrderOut, PaymentConfirm, PaymentOut,
    ReturnCreate, ReturnOut, ReturnUpdate, ReviewCreate, ReviewOut, WishlistOut
)
from app.services import (
    audit, coupon_discount, finalize_paid_order, get_or_create_cart, money,
    release_order_inventory, reserve_cart_and_create_order
)

router = APIRouter(tags=["Shopping & Orders"])


def render_cart(cart: Cart) -> CartOut:
    lines: list[CartLineOut] = []
    subtotal = Decimal("0")
    item_count = 0
    for item in cart.items:
        variant = item.variant
        unit_price = variant.selling_price
        line_total = money(unit_price * item.quantity)
        subtotal += line_total
        item_count += item.quantity
        lines.append(CartLineOut(
            id=item.id,
            variant_id=variant.id,
            sku=variant.sku,
            product_name=variant.product.name,
            size=variant.size,
            color=variant.color,
            unit_price=unit_price,
            quantity=item.quantity,
            line_total=line_total,
            available_stock=variant.inventory.available if variant.inventory else 0,
        ))
    return CartOut(id=cart.id, items=lines, subtotal=money(subtotal), item_count=item_count)


def load_cart(db: Session, user_id: int) -> Cart:
    cart = db.scalar(
        select(Cart)
        .options(
            selectinload(Cart.items)
            .selectinload(CartItem.variant)
            .selectinload(ProductVariant.product),
            selectinload(Cart.items)
            .selectinload(CartItem.variant)
            .selectinload(ProductVariant.inventory),
        )
        .where(Cart.user_id == user_id)
    )
    return cart or get_or_create_cart(db, user_id)


@router.get("/cart", response_model=CartOut)
def get_cart(user: User = Depends(current_user), db: Session = Depends(get_db)):
    return render_cart(load_cart(db, user.id))


@router.post("/cart/items", response_model=CartOut, status_code=201)
def add_cart_item(payload: CartItemAdd, user: User = Depends(current_user), db: Session = Depends(get_db)):
    variant = db.scalar(
        select(ProductVariant)
        .options(selectinload(ProductVariant.product), selectinload(ProductVariant.inventory))
        .where(ProductVariant.id == payload.variant_id)
    )
    if not variant or not variant.is_active or not variant.product.is_active:
        raise HTTPException(status_code=404, detail="Product variant not found")
    cart = get_or_create_cart(db, user.id)
    item = db.scalar(select(CartItem).where(CartItem.cart_id == cart.id, CartItem.variant_id == variant.id))
    desired = payload.quantity + (item.quantity if item else 0)
    if not variant.inventory or desired > variant.inventory.available:
        raise HTTPException(status_code=409, detail="Requested quantity exceeds available stock")
    if item:
        item.quantity = desired
    else:
        db.add(CartItem(cart_id=cart.id, variant_id=variant.id, quantity=payload.quantity))
    db.commit()
    return render_cart(load_cart(db, user.id))


@router.patch("/cart/items/{item_id}", response_model=CartOut)
def update_cart_item(item_id: int, payload: CartItemUpdate, user: User = Depends(current_user), db: Session = Depends(get_db)):
    cart = load_cart(db, user.id)
    item = next((line for line in cart.items if line.id == item_id), None)
    if not item:
        raise HTTPException(status_code=404, detail="Cart item not found")
    if not item.variant.inventory or payload.quantity > item.variant.inventory.available:
        raise HTTPException(status_code=409, detail="Requested quantity exceeds available stock")
    item.quantity = payload.quantity
    db.commit()
    return render_cart(load_cart(db, user.id))


@router.delete("/cart/items/{item_id}", response_model=CartOut)
def remove_cart_item(item_id: int, user: User = Depends(current_user), db: Session = Depends(get_db)):
    cart = load_cart(db, user.id)
    item = next((line for line in cart.items if line.id == item_id), None)
    if not item:
        raise HTTPException(status_code=404, detail="Cart item not found")
    db.delete(item)
    db.commit()
    return render_cart(load_cart(db, user.id))


@router.delete("/cart", response_model=Message)
def clear_cart(user: User = Depends(current_user), db: Session = Depends(get_db)):
    cart = load_cart(db, user.id)
    for item in list(cart.items):
        db.delete(item)
    db.commit()
    return Message(message="Cart cleared")


@router.post("/coupons/validate", response_model=CouponResult)
def validate_coupon(payload: CouponValidation, db: Session = Depends(get_db)):
    coupon = db.scalar(select(Coupon).where(func.upper(Coupon.code) == payload.code.upper()))
    if not coupon:
        return CouponResult(valid=False, code=payload.code.upper(), discount=0, message="Coupon not found")
    try:
        discount = coupon_discount(coupon, payload.subtotal)
        return CouponResult(valid=True, code=coupon.code, discount=discount, message="Coupon is valid")
    except HTTPException as exc:
        return CouponResult(valid=False, code=coupon.code, discount=0, message=str(exc.detail))


@router.get("/wishlist", response_model=list[WishlistOut])
def list_wishlist(user: User = Depends(current_user), db: Session = Depends(get_db)):
    return list(db.scalars(
        select(WishlistItem)
        .options(
            selectinload(WishlistItem.product)
            .selectinload(Product.variants)
            .selectinload(ProductVariant.inventory)
        )
        .where(WishlistItem.user_id == user.id)
        .order_by(WishlistItem.created_at.desc())
    ))


@router.post("/wishlist/{product_id}", response_model=WishlistOut, status_code=201)
def add_wishlist(product_id: int, user: User = Depends(current_user), db: Session = Depends(get_db)):
    product = db.get(Product, product_id)
    if not product or not product.is_active:
        raise HTTPException(status_code=404, detail="Product not found")
    item = WishlistItem(user_id=user.id, product_id=product_id)
    db.add(item)
    try:
        db.commit()
        return db.scalar(
            select(WishlistItem)
            .options(selectinload(WishlistItem.product).selectinload(Product.variants).selectinload(ProductVariant.inventory))
            .where(WishlistItem.id == item.id)
        )
    except IntegrityError:
        db.rollback()
        raise HTTPException(status_code=409, detail="Product is already in wishlist")


@router.delete("/wishlist/{product_id}", status_code=204)
def remove_wishlist(product_id: int, user: User = Depends(current_user), db: Session = Depends(get_db)):
    item = db.scalar(select(WishlistItem).where(WishlistItem.user_id == user.id, WishlistItem.product_id == product_id))
    if not item:
        raise HTTPException(status_code=404, detail="Wishlist item not found")
    db.delete(item)
    db.commit()


@router.post("/orders/checkout", response_model=OrderOut, status_code=201)
def checkout(
    payload: CheckoutRequest,
    idempotency_key: str = Header(..., alias="Idempotency-Key", min_length=8, max_length=120),
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
):
    address = db.scalar(select(Address).where(Address.id == payload.address_id, Address.user_id == user.id))
    if not address:
        raise HTTPException(status_code=400, detail="Shipping address does not belong to the user")
    coupon = None
    if payload.coupon_code:
        coupon = db.scalar(select(Coupon).where(func.upper(Coupon.code) == payload.coupon_code.upper()))
        if not coupon:
            raise HTTPException(status_code=400, detail="Coupon not found")
    try:
        order = reserve_cart_and_create_order(
            db, user, address.id, payload.payment_method, coupon, payload.notes, idempotency_key
        )
        db.commit()
        return db.scalar(select(Order).options(selectinload(Order.items)).where(Order.id == order.id))
    except Exception:
        db.rollback()
        raise


@router.get("/orders", response_model=list[OrderOut])
def list_orders(
    skip: int = Query(default=0, ge=0),
    limit: int = Query(default=20, ge=1, le=100),
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
):
    return list(db.scalars(
        select(Order).options(selectinload(Order.items))
        .where(Order.user_id == user.id)
        .order_by(Order.created_at.desc()).offset(skip).limit(limit)
    ))


@router.get("/orders/{order_id}", response_model=OrderOut)
def get_order(order_id: int, user: User = Depends(current_user), db: Session = Depends(get_db)):
    order = db.scalar(select(Order).options(selectinload(Order.items)).where(Order.id == order_id))
    if not order or (order.user_id != user.id and user.role not in {UserRole.ADMIN, UserRole.SUPPORT}):
        raise HTTPException(status_code=404, detail="Order not found")
    return order


@router.post("/orders/{order_id}/cancel", response_model=OrderOut)
def cancel_order(order_id: int, user: User = Depends(current_user), db: Session = Depends(get_db)):
    order = db.scalar(select(Order).options(selectinload(Order.items)).where(Order.id == order_id, Order.user_id == user.id))
    if not order:
        raise HTTPException(status_code=404, detail="Order not found")
    if order.status not in {OrderStatus.PENDING_PAYMENT, OrderStatus.CONFIRMED, OrderStatus.PROCESSING}:
        raise HTTPException(status_code=409, detail="Order can no longer be cancelled")
    release_order_inventory(db, order, user)
    db.commit()
    return order


@router.post("/orders/{order_id}/payment", response_model=PaymentOut)
def confirm_payment(
    order_id: int,
    payload: PaymentConfirm,
    idempotency_key: str = Header(..., alias="Idempotency-Key", min_length=8, max_length=120),
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
):
    order = db.scalar(select(Order).options(selectinload(Order.items)).where(Order.id == order_id, Order.user_id == user.id))
    if not order:
        raise HTTPException(status_code=404, detail="Order not found")
    if order.payment_method == PaymentMethod.COD:
        raise HTTPException(status_code=409, detail="COD orders are paid at delivery")
    existing = db.scalar(select(Payment).where(Payment.order_id == order.id, Payment.idempotency_key == idempotency_key))
    if existing:
        return existing
    if order.status == OrderStatus.CANCELLED:
        raise HTTPException(status_code=409, detail="Cancelled order cannot be paid")
    payment = Payment(
        order_id=order.id,
        amount=order.total,
        method=order.payment_method,
        status=PaymentStatus.SUCCEEDED if payload.simulate_success else PaymentStatus.FAILED,
        idempotency_key=idempotency_key,
        provider_reference=payload.provider_reference or f"MOCK-{uuid4().hex[:12].upper()}",
    )
    db.add(payment)
    if payload.simulate_success:
        finalize_paid_order(db, order, user)
        audit(db, user, "payment.succeeded", "order", order.id, payment.provider_reference)
    else:
        order.payment_status = PaymentStatus.FAILED
        audit(db, user, "payment.failed", "order", order.id, payment.provider_reference)
    db.commit()
    db.refresh(payment)
    return payment


@router.get("/products/{product_id}/reviews", response_model=list[ReviewOut])
def list_reviews(product_id: int, db: Session = Depends(get_db)):
    return list(db.scalars(select(Review).where(Review.product_id == product_id, Review.is_approved.is_(True)).order_by(Review.created_at.desc())))


@router.post("/products/{product_id}/reviews", response_model=ReviewOut, status_code=201)
def create_review(product_id: int, payload: ReviewCreate, user: User = Depends(current_user), db: Session = Depends(get_db)):
    purchased = db.scalar(
        select(OrderItem.id)
        .join(Order, Order.id == OrderItem.order_id)
        .join(ProductVariant, ProductVariant.id == OrderItem.variant_id)
        .where(Order.user_id == user.id, Order.status == OrderStatus.DELIVERED, ProductVariant.product_id == product_id)
        .limit(1)
    )
    if not purchased:
        raise HTTPException(status_code=403, detail="Only verified purchasers can review this product")
    review = Review(user_id=user.id, product_id=product_id, **payload.model_dump())
    db.add(review)
    try:
        db.commit()
        db.refresh(review)
        return review
    except IntegrityError:
        db.rollback()
        raise HTTPException(status_code=409, detail="You have already reviewed this product")


@router.post("/returns", response_model=ReturnOut, status_code=201)
def request_return(payload: ReturnCreate, user: User = Depends(current_user), db: Session = Depends(get_db)):
    order_item = db.scalar(
        select(OrderItem).join(Order).where(
            OrderItem.id == payload.order_item_id,
            Order.user_id == user.id,
            Order.status == OrderStatus.DELIVERED,
        )
    )
    if not order_item:
        raise HTTPException(status_code=404, detail="Delivered order item not found")
    previous_qty = db.scalar(select(func.coalesce(func.sum(ReturnRequest.quantity), 0)).where(
        ReturnRequest.order_item_id == order_item.id,
        ReturnRequest.status.not_in([ReturnStatus.REJECTED]),
    ))
    if payload.quantity + int(previous_qty or 0) > order_item.quantity:
        raise HTTPException(status_code=409, detail="Return quantity exceeds purchased quantity")
    request = ReturnRequest(
        order_item_id=order_item.id,
        user_id=user.id,
        quantity=payload.quantity,
        reason=payload.reason,
        refund_amount=money(order_item.unit_price * payload.quantity),
    )
    db.add(request)
    audit(db, user, "return.request", "order_item", order_item.id)
    db.commit()
    db.refresh(request)
    return request


@router.get("/returns", response_model=list[ReturnOut])
def list_returns(user: User = Depends(current_user), db: Session = Depends(get_db)):
    query = select(ReturnRequest).order_by(ReturnRequest.created_at.desc())
    if user.role not in {UserRole.ADMIN, UserRole.SUPPORT}:
        query = query.where(ReturnRequest.user_id == user.id)
    return list(db.scalars(query))


@router.patch("/returns/{return_id}", response_model=ReturnOut)
def update_return(
    return_id: int,
    payload: ReturnUpdate,
    db: Session = Depends(get_db),
    actor: User = Depends(require_roles(UserRole.ADMIN, UserRole.SUPPORT)),
):
    request = db.get(ReturnRequest, return_id)
    if not request:
        raise HTTPException(status_code=404, detail="Return request not found")
    previous_status = request.status
    request.status = payload.status
    if payload.refund_amount is not None:
        request.refund_amount = payload.refund_amount
    request.resolution_note = payload.resolution_note
    if payload.status == ReturnStatus.RECEIVED and previous_status not in {ReturnStatus.RECEIVED, ReturnStatus.REFUNDED}:
        variant = db.get(ProductVariant, request.order_item.variant_id)
        if variant and variant.inventory:
            variant.inventory.on_hand += request.quantity
            db.add(InventoryMovement(
                variant_id=variant.id,
                movement_type=InventoryMovementType.RETURN,
                quantity=request.quantity,
                reference=f"RETURN-{request.id}",
                created_by=actor.id,
            ))
    audit(db, actor, "return.update", "return", request.id, payload.status.value)
    db.commit()
    db.refresh(request)
    return request
