from decimal import Decimal
from sqlalchemy import select

from app.database import Base, SessionLocal, engine
from app.models import (
    Address,
    Brand,
    Cart,
    Category,
    Coupon,
    DiscountType,
    Gender,
    InventoryMovement,
    InventoryMovementType,
    InventoryStock,
    Product,
    ProductVariant,
    Supplier,
    User,
    UserRole,
)
from app.security import hash_password

PASSWORD = "Password@123"


def ensure_user(db, email: str, full_name: str, role: UserRole) -> User:
    user = db.scalar(select(User).where(User.email == email))
    if user:
        return user
    user = User(
        email=email,
        full_name=full_name,
        role=role,
        is_active=True,
        is_verified=True,
        password_hash=hash_password(PASSWORD),
    )
    db.add(user)
    db.flush()
    db.add(Cart(user_id=user.id))
    return user


def main() -> None:
    Base.metadata.create_all(bind=engine)
    with SessionLocal() as db:
        admin = ensure_user(db, "admin@commerce.example.com", "Commerce Administrator", UserRole.ADMIN)
        ensure_user(db, "catalog@commerce.example.com", "Catalog Manager", UserRole.CATALOG_MANAGER)
        ensure_user(db, "warehouse@commerce.example.com", "Warehouse Manager", UserRole.WAREHOUSE_MANAGER)
        ensure_user(db, "support@commerce.example.com", "Customer Support", UserRole.SUPPORT)
        customer = ensure_user(db, "customer@commerce.example.com", "Demo Customer", UserRole.CUSTOMER)

        if not db.scalar(select(Address).where(Address.user_id == customer.id)):
            db.add(Address(
                user_id=customer.id,
                label="Home",
                recipient_name="Demo Customer",
                phone="9999999999",
                line1="10 Commerce Street",
                city="Dehradun",
                state="Uttarakhand",
                postal_code="248001",
                country="India",
                is_default=True,
            ))

        category = db.scalar(select(Category).where(Category.slug == "electronics"))
        if not category:
            category = Category(
                name="Electronics",
                slug="electronics",
                description="Consumer electronics and accessories",
            )
            db.add(category)
            db.flush()

        brand = db.scalar(select(Brand).where(Brand.slug == "mathtech-commerce"))
        if not brand:
            brand = Brand(
                name="MathTech Commerce",
                slug="mathtech-commerce",
                description="Demonstration enterprise retail brand",
            )
            db.add(brand)
            db.flush()

        product = db.scalar(select(Product).where(Product.slug == "wireless-headphones-pro"))
        if not product:
            product = Product(
                name="Wireless Headphones Pro",
                slug="wireless-headphones-pro",
                description="Premium wireless headphones with active noise cancellation and long battery life.",
                category_id=category.id,
                brand_id=brand.id,
                base_price=Decimal("4999.00"),
                gender=Gender.UNISEX,
                material="ABS and aluminium",
                care_instructions="Keep dry and use the supplied charging cable.",
                product_type="physical",
                weight_grams=280,
                warranty_months=12,
                specifications={"battery_hours": 40, "bluetooth": "5.3", "noise_cancellation": True},
                is_featured=True,
            )
            db.add(product)
            db.flush()

        variant = db.scalar(select(ProductVariant).where(ProductVariant.sku == "ELEC-HP-PRO-BLK"))
        if not variant:
            variant = ProductVariant(
                product_id=product.id,
                sku="ELEC-HP-PRO-BLK",
                variant_name="Black Edition",
                size="Standard",
                color="Black",
                color_hex="#111111",
                attributes={"finish": "matte", "connector": "USB-C"},
            )
            db.add(variant)
            db.flush()
            db.add(InventoryStock(variant_id=variant.id, on_hand=50, reserved=0, reorder_level=10))
            db.add(InventoryMovement(
                variant_id=variant.id,
                movement_type=InventoryMovementType.STOCK_IN,
                quantity=50,
                reference="SEED",
                created_by=admin.id,
            ))

        if not db.scalar(select(Coupon).where(Coupon.code == "WELCOME10")):
            db.add(Coupon(
                code="WELCOME10",
                discount_type=DiscountType.PERCENT,
                value=Decimal("10"),
                minimum_order=Decimal("1000"),
                maximum_discount=Decimal("500"),
                is_active=True,
            ))

        if not db.scalar(select(Supplier).where(Supplier.name == "Demo Distribution Pvt Ltd")):
            db.add(Supplier(
                name="Demo Distribution Pvt Ltd",
                contact_name="Supply Team",
                email="supply@example.com",
                phone="9999990000",
                address="Industrial Area, Dehradun, India",
                tax_identifier="GST-DEMO-001",
            ))

        db.commit()

    print("Seed completed.")
    print("Password for every demo account: Password@123")
    print("Admin: admin@commerce.example.com")
    print("Catalog: catalog@commerce.example.com")
    print("Warehouse: warehouse@commerce.example.com")
    print("Support: support@commerce.example.com")
    print("Customer: customer@commerce.example.com")


if __name__ == "__main__":
    main()
