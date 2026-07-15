from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from pydantic import BaseModel, ConfigDict, EmailStr, Field, field_validator
from app.models import (
    DiscountType, Gender, OrderStatus, PaymentMethod, PaymentStatus,
    PurchaseOrderStatus, ReturnStatus, ShipmentStatus, UserRole
)


class ORMModel(BaseModel):
    model_config = ConfigDict(from_attributes=True)


class Message(BaseModel):
    message: str


class TokenPair(BaseModel):
    access_token: str
    refresh_token: str
    token_type: str = "bearer"


class RefreshRequest(BaseModel):
    refresh_token: str


class RegisterRequest(BaseModel):
    email: EmailStr
    full_name: str = Field(min_length=2, max_length=160)
    password: str = Field(min_length=8, max_length=128)

    @field_validator("password")
    @classmethod
    def strong_password(cls, value: str) -> str:
        if not any(c.isupper() for c in value) or not any(c.islower() for c in value) or not any(c.isdigit() for c in value):
            raise ValueError("Password must contain upper-case, lower-case and numeric characters")
        return value


class LoginRequest(BaseModel):
    email: EmailStr
    password: str


class AuthActionResponse(BaseModel):
    message: str
    debug_token: str | None = None


class TokenActionRequest(BaseModel):
    token: str = Field(min_length=20, max_length=255)


class ForgotPasswordRequest(BaseModel):
    email: EmailStr


class ResetPasswordRequest(TokenActionRequest):
    new_password: str = Field(min_length=8, max_length=128)

    @field_validator("new_password")
    @classmethod
    def strong_new_password(cls, value: str) -> str:
        if not any(c.isupper() for c in value) or not any(c.islower() for c in value) or not any(c.isdigit() for c in value):
            raise ValueError("Password must contain upper-case, lower-case and numeric characters")
        return value


class ChangePasswordRequest(BaseModel):
    current_password: str
    new_password: str = Field(min_length=8, max_length=128)

    @field_validator("new_password")
    @classmethod
    def strong_change_password(cls, value: str) -> str:
        if not any(c.isupper() for c in value) or not any(c.islower() for c in value) or not any(c.isdigit() for c in value):
            raise ValueError("Password must contain upper-case, lower-case and numeric characters")
        return value


class UserOut(ORMModel):
    id: int
    email: EmailStr
    full_name: str
    role: UserRole
    is_active: bool
    is_verified: bool
    last_login_at: datetime | None
    created_at: datetime


class UserRoleUpdate(BaseModel):
    role: UserRole


class AddressCreate(BaseModel):
    label: str = Field(default="Home", max_length=50)
    recipient_name: str = Field(min_length=2, max_length=160)
    phone: str = Field(min_length=7, max_length=30)
    line1: str = Field(min_length=3, max_length=255)
    line2: str | None = Field(default=None, max_length=255)
    city: str = Field(min_length=2, max_length=100)
    state: str = Field(min_length=2, max_length=100)
    postal_code: str = Field(min_length=3, max_length=20)
    country: str = Field(default="India", max_length=100)
    is_default: bool = False


class AddressOut(AddressCreate, ORMModel):
    id: int
    user_id: int
    created_at: datetime


class CategoryCreate(BaseModel):
    name: str = Field(min_length=2, max_length=120)
    slug: str = Field(min_length=2, max_length=140, pattern=r"^[a-z0-9-]+$")
    description: str | None = None
    is_active: bool = True


class CategoryUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=2, max_length=120)
    slug: str | None = Field(default=None, min_length=2, max_length=140, pattern=r"^[a-z0-9-]+$")
    description: str | None = None
    is_active: bool | None = None


class CategoryOut(CategoryCreate, ORMModel):
    id: int
    created_at: datetime


class BrandCreate(BaseModel):
    name: str = Field(min_length=2, max_length=120)
    slug: str = Field(min_length=2, max_length=140, pattern=r"^[a-z0-9-]+$")
    description: str | None = None
    is_active: bool = True


class BrandUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=2, max_length=120)
    slug: str | None = Field(default=None, min_length=2, max_length=140, pattern=r"^[a-z0-9-]+$")
    description: str | None = None
    is_active: bool | None = None


class BrandOut(BrandCreate, ORMModel):
    id: int
    created_at: datetime


class VariantCreate(BaseModel):
    sku: str = Field(min_length=2, max_length=80)
    variant_name: str | None = Field(default=None, max_length=120)
    size: str = Field(default="Standard", min_length=1, max_length=40)
    color: str = Field(default="Default", min_length=1, max_length=80)
    color_hex: str | None = Field(default=None, max_length=10)
    attributes: dict | None = None
    barcode: str | None = Field(default=None, max_length=80)
    price_override: Decimal | None = Field(default=None, ge=0)
    initial_stock: int = Field(default=0, ge=0)
    reorder_level: int = Field(default=5, ge=0)
    is_active: bool = True

class VariantUpdate(BaseModel):
    variant_name: str | None = Field(default=None, max_length=120)
    size: str | None = Field(default=None, min_length=1, max_length=40)
    color: str | None = Field(default=None, min_length=1, max_length=80)
    color_hex: str | None = Field(default=None, max_length=10)
    attributes: dict | None = None
    barcode: str | None = Field(default=None, max_length=80)
    price_override: Decimal | None = Field(default=None, ge=0)
    is_active: bool | None = None

class InventoryOut(ORMModel):
    on_hand: int
    reserved: int
    reorder_level: int
    available: int


class VariantOut(ORMModel):
    id: int
    sku: str
    size: str
    color: str
    color_hex: str | None
    variant_name: str | None
    attributes: dict | None
    barcode: str | None
    price_override: Decimal | None
    selling_price: Decimal
    is_active: bool
    inventory: InventoryOut | None


class ProductCreate(BaseModel):
    name: str = Field(min_length=2, max_length=180)
    slug: str = Field(min_length=2, max_length=200, pattern=r"^[a-z0-9-]+$")
    description: str = Field(min_length=10)
    category_id: int
    brand_id: int | None = None
    base_price: Decimal = Field(gt=0)
    gender: Gender = Gender.UNISEX
    material: str | None = Field(default=None, max_length=180)
    care_instructions: str | None = None
    product_type: str = Field(default="physical", min_length=2, max_length=60)
    weight_grams: int | None = Field(default=None, ge=0)
    warranty_months: int | None = Field(default=None, ge=0)
    specifications: dict | None = None
    image_url: str | None = Field(default=None, max_length=500)
    is_featured: bool = False
    is_active: bool = True

class ProductUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=2, max_length=180)
    slug: str | None = Field(default=None, min_length=2, max_length=200, pattern=r"^[a-z0-9-]+$")
    description: str | None = Field(default=None, min_length=10)
    category_id: int | None = None
    brand_id: int | None = None
    base_price: Decimal | None = Field(default=None, gt=0)
    gender: Gender | None = None
    material: str | None = Field(default=None, max_length=180)
    care_instructions: str | None = None
    product_type: str | None = Field(default=None, min_length=2, max_length=60)
    weight_grams: int | None = Field(default=None, ge=0)
    warranty_months: int | None = Field(default=None, ge=0)
    specifications: dict | None = None
    image_url: str | None = Field(default=None, max_length=500)
    is_featured: bool | None = None
    is_active: bool | None = None

class ProductOut(ORMModel):
    id: int
    name: str
    slug: str
    description: str
    category_id: int
    brand_id: int | None
    base_price: Decimal
    gender: Gender
    material: str | None
    care_instructions: str | None
    product_type: str
    weight_grams: int | None
    warranty_months: int | None
    specifications: dict | None
    image_url: str | None
    is_featured: bool
    is_active: bool
    variants: list[VariantOut] = []
    created_at: datetime


class InventoryAdjust(BaseModel):
    quantity_delta: int
    reorder_level: int | None = Field(default=None, ge=0)
    reference: str | None = Field(default=None, max_length=120)
    note: str | None = Field(default=None, max_length=255)

    @field_validator("quantity_delta")
    @classmethod
    def non_zero_delta(cls, value: int) -> int:
        if value == 0:
            raise ValueError("quantity_delta must not be zero")
        return value


class CartItemAdd(BaseModel):
    variant_id: int
    quantity: int = Field(ge=1, le=20)


class CartItemUpdate(BaseModel):
    quantity: int = Field(ge=1, le=20)


class CartLineOut(BaseModel):
    id: int
    variant_id: int
    sku: str
    product_name: str
    size: str
    color: str
    unit_price: Decimal
    quantity: int
    line_total: Decimal
    available_stock: int


class CartOut(BaseModel):
    id: int
    items: list[CartLineOut]
    subtotal: Decimal
    item_count: int


class CouponCreate(BaseModel):
    code: str = Field(min_length=3, max_length=40)
    discount_type: DiscountType
    value: Decimal = Field(gt=0)
    minimum_order: Decimal = Field(default=0, ge=0)
    maximum_discount: Decimal | None = Field(default=None, ge=0)
    starts_at: datetime | None = None
    ends_at: datetime | None = None
    usage_limit: int | None = Field(default=None, ge=1)
    is_active: bool = True


class CouponOut(CouponCreate, ORMModel):
    id: int
    used_count: int
    created_at: datetime


class CouponValidation(BaseModel):
    code: str
    subtotal: Decimal = Field(ge=0)


class CouponResult(BaseModel):
    valid: bool
    code: str
    discount: Decimal
    message: str


class CheckoutRequest(BaseModel):
    address_id: int
    payment_method: PaymentMethod
    coupon_code: str | None = Field(default=None, max_length=40)
    notes: str | None = None


class OrderItemOut(ORMModel):
    id: int
    variant_id: int
    product_name: str
    sku: str
    size: str
    color: str
    unit_price: Decimal
    quantity: int
    line_total: Decimal


class OrderOut(ORMModel):
    id: int
    order_number: str
    user_id: int
    address_id: int
    status: OrderStatus
    payment_status: PaymentStatus
    payment_method: PaymentMethod
    subtotal: Decimal
    discount: Decimal
    tax: Decimal
    shipping_fee: Decimal
    total: Decimal
    coupon_code: str | None
    notes: str | None
    shipping_address_snapshot: dict | None
    items: list[OrderItemOut]
    created_at: datetime


class PaymentConfirm(BaseModel):
    provider_reference: str | None = Field(default=None, max_length=120)
    simulate_success: bool = True


class PaymentOut(ORMModel):
    id: int
    order_id: int
    amount: Decimal
    method: PaymentMethod
    status: PaymentStatus
    provider_reference: str | None
    created_at: datetime


class OrderStatusUpdate(BaseModel):
    status: OrderStatus


class WishlistOut(BaseModel):
    id: int
    product: ProductOut
    created_at: datetime


class ReviewCreate(BaseModel):
    rating: int = Field(ge=1, le=5)
    title: str | None = Field(default=None, max_length=160)
    comment: str | None = None


class ReviewOut(ORMModel):
    id: int
    user_id: int
    product_id: int
    rating: int
    title: str | None
    comment: str | None
    is_approved: bool
    created_at: datetime


class ReturnCreate(BaseModel):
    order_item_id: int
    quantity: int = Field(ge=1)
    reason: str = Field(min_length=5)


class ReturnUpdate(BaseModel):
    status: ReturnStatus
    refund_amount: Decimal | None = Field(default=None, ge=0)
    resolution_note: str | None = None


class ReturnOut(ORMModel):
    id: int
    order_item_id: int
    user_id: int
    quantity: int
    reason: str
    status: ReturnStatus
    refund_amount: Decimal
    resolution_note: str | None
    created_at: datetime


class DashboardOut(BaseModel):
    users: int
    active_products: int
    variants: int
    low_stock_variants: int
    total_orders: int
    delivered_orders: int
    gross_revenue: Decimal
    pending_returns: int


class SupplierCreate(BaseModel):
    name: str = Field(min_length=2, max_length=180)
    contact_name: str | None = Field(default=None, max_length=160)
    email: EmailStr | None = None
    phone: str | None = Field(default=None, max_length=40)
    address: str | None = None
    tax_identifier: str | None = Field(default=None, max_length=80)
    is_active: bool = True


class SupplierUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=2, max_length=180)
    contact_name: str | None = Field(default=None, max_length=160)
    email: EmailStr | None = None
    phone: str | None = Field(default=None, max_length=40)
    address: str | None = None
    tax_identifier: str | None = Field(default=None, max_length=80)
    is_active: bool | None = None


class SupplierOut(SupplierCreate, ORMModel):
    id: int
    created_at: datetime


class PurchaseOrderItemCreate(BaseModel):
    variant_id: int
    quantity: int = Field(ge=1)
    unit_cost: Decimal = Field(gt=0)


class PurchaseOrderCreate(BaseModel):
    supplier_id: int
    expected_at: datetime | None = None
    notes: str | None = None
    items: list[PurchaseOrderItemCreate] = Field(min_length=1)


class PurchaseOrderItemOut(ORMModel):
    id: int
    variant_id: int
    quantity: int
    received_quantity: int
    unit_cost: Decimal


class PurchaseOrderOut(ORMModel):
    id: int
    po_number: str
    supplier_id: int
    status: PurchaseOrderStatus
    expected_at: datetime | None
    total_cost: Decimal
    notes: str | None
    created_by: int
    items: list[PurchaseOrderItemOut]
    created_at: datetime


class PurchaseOrderStatusUpdate(BaseModel):
    status: PurchaseOrderStatus


class PurchaseOrderReceiveItem(BaseModel):
    item_id: int
    quantity: int = Field(ge=1)


class PurchaseOrderReceive(BaseModel):
    items: list[PurchaseOrderReceiveItem] = Field(min_length=1)
    reference: str | None = Field(default=None, max_length=120)


class ShipmentCreate(BaseModel):
    order_id: int
    carrier: str = Field(min_length=2, max_length=120)
    service_level: str | None = Field(default=None, max_length=80)
    tracking_number: str = Field(min_length=3, max_length=120)
    tracking_url: str | None = Field(default=None, max_length=500)


class ShipmentUpdate(BaseModel):
    status: ShipmentStatus
    tracking_url: str | None = Field(default=None, max_length=500)


class ShipmentOut(ORMModel):
    id: int
    order_id: int
    carrier: str
    service_level: str | None
    tracking_number: str
    status: ShipmentStatus
    tracking_url: str | None
    shipped_at: datetime | None
    delivered_at: datetime | None
    created_at: datetime
