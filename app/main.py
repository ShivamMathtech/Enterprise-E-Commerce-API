from contextlib import asynccontextmanager
from uuid import uuid4
from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.encoders import jsonable_encoder
from fastapi.responses import JSONResponse
from sqlalchemy.exc import IntegrityError
from app.config import get_settings
from app.database import Base, engine
from app.routes import admin, auth, catalog, health, operations, shop, users

settings = get_settings()


@asynccontextmanager
async def lifespan(_: FastAPI):
    if settings.environment in {"development", "test"}:
        Base.metadata.create_all(bind=engine)
    yield


app = FastAPI(
    title=settings.app_name,
    version="1.0.0",
    description=(
        "Enterprise e-commerce backend for products and retail goods. "
        "Includes product variants, inventory, procurement, carts, orders, payments, fulfilment, promotions, reviews and returns."
    ),
    lifespan=lifespan,
    openapi_tags=[
        {"name": "Authentication", "description": "Registration, login and token lifecycle."},
        {"name": "Users & Addresses", "description": "User administration and shipping addresses."},
        {"name": "Catalog", "description": "Categories, brands, products, variants and inventory."},
        {"name": "Shopping & Orders", "description": "Cart, wishlist, checkout, payments, reviews and returns."},
        {"name": "Administration", "description": "Order operations, coupons, analytics and audit logs."},
        {"name": "Supply Chain & Fulfilment", "description": "Suppliers, purchase orders, receipts, shipments and tracking."},
        {"name": "System", "description": "Health and readiness probes."},
    ],
)
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origin_list,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.middleware("http")
async def request_context(request: Request, call_next):
    request_id = request.headers.get("X-Request-ID", uuid4().hex)
    request.state.request_id = request_id
    response = await call_next(request)
    response.headers["X-Request-ID"] = request_id
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["Referrer-Policy"] = "no-referrer"
    return response


@app.exception_handler(RequestValidationError)
async def validation_error(request: Request, exc: RequestValidationError):
    return JSONResponse(
        status_code=422,
        content={
            "error": {
                "code": "VALIDATION_ERROR",
                "message": "Request validation failed",
                "details": jsonable_encoder(exc.errors()),
                "request_id": getattr(request.state, "request_id", None),
            }
        },
    )


@app.exception_handler(IntegrityError)
async def integrity_error(request: Request, _: IntegrityError):
    return JSONResponse(
        status_code=409,
        content={
            "error": {
                "code": "CONFLICT",
                "message": "The request conflicts with an existing record",
                "request_id": getattr(request.state, "request_id", None),
            }
        },
    )


app.include_router(health.router, prefix="/api/v1")
app.include_router(auth.router, prefix="/api/v1")
app.include_router(users.router, prefix="/api/v1")
app.include_router(catalog.router, prefix="/api/v1")
app.include_router(shop.router, prefix="/api/v1")
app.include_router(operations.router, prefix="/api/v1")
app.include_router(admin.router, prefix="/api/v1")
