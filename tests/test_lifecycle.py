import os
from pathlib import Path

TEST_DB = Path(__file__).parent / "ecommerce_test.db"
if TEST_DB.exists():
    TEST_DB.unlink()
os.environ["DATABASE_URL"] = f"sqlite:///{TEST_DB}"
os.environ["ENVIRONMENT"] = "test"
os.environ["JWT_SECRET"] = "test-secret-with-enough-entropy-1234567890"

from fastapi.testclient import TestClient
from sqlalchemy import select

from app.database import SessionLocal
from app.main import app
from app.models import User, UserRole


def auth(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def assert_ok(response, expected: int = 200):
    assert response.status_code == expected, response.text
    return response.json() if response.content else None


def register(client: TestClient, email: str, name: str, password: str) -> dict:
    return assert_ok(client.post("/api/v1/auth/register", json={
        "email": email,
        "full_name": name,
        "password": password,
    }), 201)


def promote(email: str, role: UserRole) -> None:
    with SessionLocal() as db:
        user = db.scalar(select(User).where(User.email == email))
        assert user
        user.role = role
        db.commit()


def test_complete_enterprise_ecommerce_lifecycle():
    with TestClient(app) as client:
        register(client, "admin@example.com", "Commerce Admin", "AdminPass123")
        register(client, "warehouse@example.com", "Warehouse Manager", "Warehouse123")
        customer_tokens = register(client, "customer@example.com", "Commerce Customer", "Customer123")
        promote("admin@example.com", UserRole.ADMIN)
        promote("warehouse@example.com", UserRole.WAREHOUSE_MANAGER)

        admin_login = assert_ok(client.post("/api/v1/auth/login", json={
            "email": "admin@example.com", "password": "AdminPass123"
        }))
        warehouse_login = assert_ok(client.post("/api/v1/auth/login", json={
            "email": "warehouse@example.com", "password": "Warehouse123"
        }))
        admin_h = auth(admin_login["access_token"])
        warehouse_h = auth(warehouse_login["access_token"])
        customer_h = auth(customer_tokens["access_token"])

        category = assert_ok(client.post("/api/v1/catalog/categories", headers=admin_h, json={
            "name": "Electronics", "slug": "electronics", "description": "Consumer electronics"
        }), 201)
        brand = assert_ok(client.post("/api/v1/catalog/brands", headers=admin_h, json={
            "name": "MathTech Commerce", "slug": "mathtech-commerce", "description": "Demo retail brand"
        }), 201)
        product = assert_ok(client.post("/api/v1/catalog/products", headers=admin_h, json={
            "name": "Wireless Headphones Pro",
            "slug": "wireless-headphones-pro",
            "description": "Premium wireless headphones with active noise cancellation and long battery life.",
            "category_id": category["id"],
            "brand_id": brand["id"],
            "base_price": "4999.00",
            "gender": "unisex",
            "material": "ABS and aluminium",
            "product_type": "physical",
            "weight_grams": 280,
            "warranty_months": 12,
            "specifications": {"battery_hours": 40, "bluetooth": "5.3"},
            "is_featured": True
        }), 201)
        variant = assert_ok(client.post(
            f"/api/v1/catalog/products/{product['id']}/variants",
            headers=admin_h,
            json={
                "sku": "ELEC-HP-PRO-BLK",
                "variant_name": "Black Edition",
                "size": "Standard",
                "color": "Black",
                "color_hex": "#111111",
                "attributes": {"finish": "matte"},
                "initial_stock": 20,
                "reorder_level": 5
            },
        ), 201)

        supplier = assert_ok(client.post("/api/v1/operations/suppliers", headers=warehouse_h, json={
            "name": "Demo Distribution Pvt Ltd",
            "contact_name": "Supply Team",
            "email": "supplier@example.com",
            "phone": "9999990000",
            "is_active": True
        }), 201)
        po = assert_ok(client.post("/api/v1/operations/purchase-orders", headers=warehouse_h, json={
            "supplier_id": supplier["id"],
            "notes": "Restock popular product",
            "items": [{"variant_id": variant["id"], "quantity": 10, "unit_cost": "3200.00"}]
        }), 201)
        po = assert_ok(client.patch(
            f"/api/v1/operations/purchase-orders/{po['id']}/status",
            headers=warehouse_h,
            json={"status": "approved"},
        ))
        po = assert_ok(client.post(
            f"/api/v1/operations/purchase-orders/{po['id']}/receive",
            headers=warehouse_h,
            json={"items": [{"item_id": po["items"][0]["id"], "quantity": 10}], "reference": "GRN-001"},
        ))
        assert po["status"] == "received"

        coupon = assert_ok(client.post("/api/v1/admin/coupons", headers=admin_h, json={
            "code": "WELCOME10",
            "discount_type": "percent",
            "value": "10",
            "minimum_order": "1000",
            "maximum_discount": "500",
            "is_active": True
        }), 201)
        address = assert_ok(client.post("/api/v1/addresses", headers=customer_h, json={
            "label": "Home",
            "recipient_name": "Commerce Customer",
            "phone": "9999999999",
            "line1": "10 Commerce Street",
            "city": "Dehradun",
            "state": "Uttarakhand",
            "postal_code": "248001",
            "country": "India",
            "is_default": True
        }), 201)
        cart = assert_ok(client.post("/api/v1/cart/items", headers=customer_h, json={
            "variant_id": variant["id"], "quantity": 2
        }), 201)
        assert cart["item_count"] == 2

        order = assert_ok(client.post(
            "/api/v1/orders/checkout",
            headers={**customer_h, "Idempotency-Key": "checkout-demo-0001"},
            json={
                "address_id": address["id"],
                "payment_method": "card",
                "coupon_code": coupon["code"],
                "notes": "Handle with care"
            },
        ), 201)
        repeated = assert_ok(client.post(
            "/api/v1/orders/checkout",
            headers={**customer_h, "Idempotency-Key": "checkout-demo-0001"},
            json={"address_id": address["id"], "payment_method": "card"},
        ), 201)
        assert repeated["id"] == order["id"]
        assert order["shipping_address_snapshot"]["city"] == "Dehradun"

        payment = assert_ok(client.post(
            f"/api/v1/orders/{order['id']}/payment",
            headers={**customer_h, "Idempotency-Key": "payment-demo-0001"},
            json={"simulate_success": True, "provider_reference": "PAY-DEMO-001"},
        ))
        assert payment["status"] == "succeeded"

        for next_status in ["processing", "packed"]:
            order = assert_ok(client.patch(
                f"/api/v1/admin/orders/{order['id']}/status",
                headers=admin_h,
                json={"status": next_status},
            ))

        shipment = assert_ok(client.post("/api/v1/operations/shipments", headers=warehouse_h, json={
            "order_id": order["id"],
            "carrier": "Demo Express",
            "service_level": "Priority",
            "tracking_number": "TRACK-DEMO-001",
            "tracking_url": "https://example.com/track/TRACK-DEMO-001"
        }), 201)
        tracked = assert_ok(client.get(
            f"/api/v1/operations/tracking/{shipment['tracking_number']}", headers=customer_h
        ))
        assert tracked["order_id"] == order["id"]
        shipment = assert_ok(client.patch(
            f"/api/v1/operations/shipments/{shipment['id']}",
            headers=warehouse_h,
            json={"status": "delivered"},
        ))
        assert shipment["status"] == "delivered"

        delivered_order = assert_ok(client.get(f"/api/v1/orders/{order['id']}", headers=customer_h))
        assert delivered_order["status"] == "delivered"

        review = assert_ok(client.post(
            f"/api/v1/products/{product['id']}/reviews",
            headers=customer_h,
            json={"rating": 5, "title": "Excellent", "comment": "Excellent sound quality and build."},
        ), 201)
        assert review["rating"] == 5

        return_request = assert_ok(client.post("/api/v1/returns", headers=customer_h, json={
            "order_item_id": delivered_order["items"][0]["id"],
            "quantity": 1,
            "reason": "Product did not meet expectations"
        }), 201)
        received = assert_ok(client.patch(
            f"/api/v1/returns/{return_request['id']}",
            headers=admin_h,
            json={"status": "received", "resolution_note": "Quality check passed"},
        ))
        assert received["status"] == "received"
        refunded = assert_ok(client.patch(
            f"/api/v1/returns/{return_request['id']}",
            headers=admin_h,
            json={"status": "refunded", "refund_amount": "4999.00", "resolution_note": "Refund issued"},
        ))
        assert refunded["status"] == "refunded"

        dashboard = assert_ok(client.get("/api/v1/admin/dashboard", headers=admin_h))
        assert dashboard["total_orders"] == 1
        assert dashboard["delivered_orders"] == 1


def test_health_and_openapi():
    with TestClient(app) as client:
        assert assert_ok(client.get("/api/v1/health"))["status"] == "ok"
        assert client.get("/openapi.json").status_code == 200


def test_email_verification_and_password_recovery():
    with TestClient(app) as client:
        tokens = register(client, "security@example.com", "Security User", "Security123")
        headers = auth(tokens["access_token"])
        requested = assert_ok(client.post("/api/v1/auth/email-verification/request", headers=headers))
        assert requested["debug_token"]
        verified = assert_ok(client.post("/api/v1/auth/email-verification/confirm", json={
            "token": requested["debug_token"]
        }))
        assert "verified" in verified["message"].lower()

        forgot = assert_ok(client.post("/api/v1/auth/password/forgot", json={
            "email": "security@example.com"
        }))
        assert forgot["debug_token"]
        assert_ok(client.post("/api/v1/auth/password/reset", json={
            "token": forgot["debug_token"],
            "new_password": "Security456"
        }))
        login = assert_ok(client.post("/api/v1/auth/login", json={
            "email": "security@example.com", "password": "Security456"
        }))
        assert login["access_token"]
