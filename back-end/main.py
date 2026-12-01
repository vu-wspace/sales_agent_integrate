import logging
import os
import time
from collections import Counter
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Annotated, Literal
from uuid import UUID

from fastapi import BackgroundTasks, Depends, FastAPI, HTTPException, Request, Response
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field, StringConstraints, field_validator

import agent_orders
import pii
import policies as policy_store
from auth_service.main import optional_session, router, session
from catalog import read_catalog, seed_catalog
from cart_service.main import router as cart_router
from database import apply_shop_sales, connect, initialize_schema
from internal_api import router as internal_router
from mailer import send_confirmation
from promotions import price_order, promotion_status, read_promotions

backend_dir = Path(__file__).resolve().parent
data_dir = Path(os.getenv("STORE_DATA_DIR", str(backend_dir / "data" / "source")))
catalog_dir = Path(os.getenv("CATALOG_DIR", str(data_dir / "output")))
Customer = Annotated[dict, Depends(session)]
# Checkout works without an account: None for a guest (orders are then tied to the phone number)
OptionalCustomer = Annotated[dict | None, Depends(optional_session)]
NonBlank = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]


@asynccontextmanager
async def lifespan(app: FastAPI):
    with connect() as db:
        initialize_schema(db)
        policy_store.seed_policies(db, data_dir / "policies")
        seed_catalog(db, catalog_dir)
        apply_shop_sales(db)
        app.state.promotions = read_promotions(db, data_dir / "promotions_sample.sql")
        # Tables for orders placed in the agent's chat, plus the same sample promotions for it
        agent_orders.ensure_tables(db, data_dir / "orders.sql", data_dir / "promotions_sample.sql")
    try:
        agent_orders.encrypt_existing()
    except pii.PiiKeyError as e:
        logging.getLogger("uvicorn.error").error("Chat orders unavailable until PII_KEY is fixed: %s", e)
    yield


app = FastAPI(title="Pocket Store API", lifespan=lifespan)
app.include_router(router)
app.include_router(cart_router)
app.include_router(internal_router)

# Per-IP request limits, the same as front-end/nginx.conf, for deployments without nginx (FastAPI Cloud).
# Off unless RATE_LIMIT=1: under Docker Compose nginx already limits, and only it knows the client's address.
RATE_LIMITS = {"auth": (5, 5), "orders": (10, 5), "chat": (10, 5)}  # zone: (requests per minute, burst), like limit_req ... nodelay
_buckets: dict[tuple[str, str], tuple[float, float]] = {}  # (zone, ip): (tokens left, last update)


def rate_zone(path):
    if path in ("/api/auth/login", "/api/auth/register"):  # not logout: no scrypt, and a 429 would keep the session
        return "auth"
    if path.startswith("/api/orders"):
        return "orders"
    if path in ("/chat/stream", "/chat/session", "/chat/order-placed", "/chat/order-cancel"):  # each message is a paid LLM call (cloud_app.py forwards them)
        return "chat"
    return None


def client_ip(request):
    # shortcut: trusts the last X-Forwarded-For hop, the one the platform's proxy appends (a client can only add hops
    # in front of it); check that the host's proxy does this before setting RATE_LIMIT=1 anywhere else
    forwarded = request.headers.get("x-forwarded-for")
    return forwarded.rsplit(",", 1)[-1].strip() if forwarded else (request.client.host if request.client else "")


def allow_request(zone, ip, now):
    per_minute, burst = RATE_LIMITS[zone]
    if len(_buckets) > 10_000:  # shortcut: forgets every bucket at once; fine for one small shop's traffic
        _buckets.clear()
    tokens, last = _buckets.get((zone, ip), (burst + 1, now))
    tokens = min(burst + 1, tokens + (now - last) * per_minute / 60)
    allowed = tokens >= 1
    _buckets[(zone, ip)] = (tokens - 1 if allowed else tokens, now)
    return allowed


@app.middleware("http")
async def rate_limit(request: Request, call_next):
    # In memory, so each replica counts on its own (FastAPI Cloud Hobby runs up to 3)
    zone = os.getenv("RATE_LIMIT") == "1" and rate_zone(request.url.path)
    if zone and not allow_request(zone, client_ip(request), time.monotonic()):
        return JSONResponse({"detail": "Too many requests"}, status_code=429)
    return await call_next(request)


class Item(BaseModel):
    variant_id: NonBlank = Field(max_length=100)
    quantity: int = Field(ge=1, le=20)


# Vietnamese mobile numbers only, as the internal API: each spelling would otherwise be a separate customer for
# the per-phone limits ("84...", "0084...", zero padding). "+84" is folded into "0" by Quote.local_phone.
PHONE_PATTERN = r"^(0|\+84)[0-9]{9}$"
# Guests (no account) can order without signing in, and every order holds stock until delivery: a small cap per
# order keeps one anonymous client from emptying the catalogue. Signed-in customers keep the 20-per-variant limit.
GUEST_MAX_PER_VARIANT = 3
GUEST_MAX_PER_ORDER = 10  # front-end/public/app.js promoErrors.guest_quantity_limit repeats 3 and 10
# Everyone, signed in or not: units ordered in the last 24 hours by the same account or the same phone. An account
# costs one request to create, so the guest cap alone did not stop one client from holding the whole catalogue.
DAILY_MAX_UNITS = 20      # app.js promoErrors.daily_quantity_limit repeats 20


class Quote(BaseModel):
    items: list[Item] = Field(min_length=1, max_length=50)
    promo_code: str | None = Field(default=None, max_length=40)
    # Optional on a quote, required on an order: per-customer promotion limits count by phone, so the checkout
    # quote must see the same phone as the order or the two price differently (409 price_changed every time)
    phone: str | None = Field(default=None, pattern=PHONE_PATTERN)

    @field_validator("phone")
    @classmethod
    def local_phone(cls, v: str | None) -> str | None:
        # "+84912345678" and "0912345678" are one customer
        return "0" + v[3:] if v and v.startswith("+84") else v


class Checkout(Quote):
    order_id: UUID
    recipient: NonBlank = Field(max_length=100)
    phone: str = Field(pattern=PHONE_PATTERN)
    email: str | None = Field(default=None, max_length=254, pattern=r"^[^\s@]+@[^\s@]+\.[^\s@]+$")
    address: NonBlank = Field(min_length=5, max_length=250)
    expected_total: int | None = Field(default=None, ge=0)


@app.get("/health")
def health():
    return {"status": "ok"}


@app.get("/api/users/me", tags=["User"])
def me(customer: Customer, response: Response):
    response.headers["Cache-Control"] = "no-store"
    return customer


@app.get("/api/products", tags=["Catalog"])
def products(response: Response, category: Literal["phone", "accessory", "charger", "all"] = "phone"):
    with connect() as db:
        db.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ")
        catalog, variants = read_catalog(db)
    response.headers["Cache-Control"] = "no-store"
    return [
        {
            "product_id": product["product_id"],
            "name": product["name"],
            "brand": product["brand"],
            "category": product["category"],
            "accessory_type": product["accessory_type"],
            "variants": variants[product["product_id"]],
        }
        for product in catalog.values()
        if category == "all" or category == product["category"]
        or (category == "charger" and product["accessory_type"] == "charger")
    ]


@app.get("/api/policies", tags=["Policies"])
def policies():
    with connect() as db:
        return policy_store.list_policies(db)


@app.get("/api/policies/{policy_id}", tags=["Policies"])
def policy(policy_id: str):
    with connect() as db:
        result = policy_store.get_policy(db, policy_id)
    if result is None:
        raise HTTPException(404, "Policy not found")
    return result


@app.get("/api/promotions", tags=["Promotions"])
def promotions(request: Request, response: Response):
    response.headers["Cache-Control"] = "no-store"
    now = datetime.now(timezone.utc)
    return [{**promo, "status": promotion_status(promo, now)} for promo in request.app.state.promotions]


def prepare_order(db, promotions, items, account_id, code, phone=None, daily_by_phone=True):
    quantities = Counter()
    for item in items:
        quantities[item.variant_id] += item.quantity
    if account_id is None and (max(quantities.values()) > GUEST_MAX_PER_VARIANT
                               or sum(quantities.values()) > GUEST_MAX_PER_ORDER):
        raise HTTPException(422, "guest_quantity_limit")
    # Orders serialize on the shop_orders lock (order()), so two orders cannot both slip under the daily limit
    recent = db.execute(
        """SELECT COALESCE(SUM(i.quantity), 0)
           FROM shop_order_items i JOIN shop_orders o ON o.id = i.order_id
           WHERE o.created_at > CURRENT_TIMESTAMP - INTERVAL '24 hours'
             AND (o.account_id = %(account)s OR o.phone = %(phone)s)""",
        {"account": account_id, "phone": phone if daily_by_phone else None},  # = NULL matches nothing
    ).fetchone()[0]
    if recent + sum(quantities.values()) > DAILY_MAX_UNITS:
        raise HTTPException(422, "daily_quantity_limit")
    catalog, variants = read_catalog(db, list(quantities))
    skus = {variant["variant_id"]: variant for group in variants.values() for variant in group}
    for sku, quantity in quantities.items():
        variant = skus.get(sku)
        if variant is None:
            raise HTTPException(422, "Unknown variant")
        if quantity > 20 or quantity > variant["stock"]:
            raise HTTPException(409, "Insufficient stock")
    price = price_order(db, promotions, skus, catalog, quantities, account_id, code, phone)
    return quantities, skus, price, catalog


@app.post("/api/orders/quote", tags=["Orders"])
def quote(body: Quote, customer: OptionalCustomer, request: Request):
    # Without a phone (checking a code before the form is filled in) per-customer limits only see the account;
    # the storefront re-quotes with the phone when the order is submitted, so it matches the order's price
    with connect() as db:
        db.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ")
        _, _, price, _ = prepare_order(
            db, request.app.state.promotions, body.items, customer and customer["id"],
            (body.promo_code or "").strip().upper(), body.phone,
            # Daily limit by account only: with the phone, anyone could read how many units a number bought today.
            # The order itself still counts the phone.
            daily_by_phone=False,
        )
        return price


@app.post("/api/orders", status_code=201, tags=["Orders"])
def order(body: Checkout, customer: OptionalCustomer, request: Request, background: BackgroundTasks):
    order_id = str(body.order_id)
    code = (body.promo_code or "").strip().upper()
    account_id = customer and customer["id"]  # None for a guest

    with connect() as db:
        # Serialize checkouts so stock and promotion budgets cannot be overspent.
        db.execute("LOCK TABLE shop_orders IN SHARE ROW EXCLUSIVE MODE")
        existing = db.execute(
            "SELECT account_id, recipient, phone, address, email, total FROM shop_orders WHERE id = %s",
            (order_id,),
        ).fetchone()
        if existing:
            quantities = Counter()
            for item in body.items:
                quantities[item.variant_id] += item.quantity
            existing_items = dict(db.execute(
                "SELECT variant_id, quantity FROM shop_order_items WHERE order_id = %s", (order_id,)
            ))
            discount, saved_code, promo_id, description = db.execute(
                """SELECT discount, requested_code, promo_id, description
                   FROM shop_order_promotions WHERE order_id = %s""",
                (order_id,),
            ).fetchone() or (0, None, None, None)
            if (existing[:5] != (account_id, body.recipient, body.phone, body.address, body.email)
                or existing_items != quantities or (saved_code or "") != code):
                raise HTTPException(409, "Order ID already used")
            return {"order_id": order_id, "total": existing[5], "subtotal": existing[5] + discount,
                    "discount": discount, "promo_id": promo_id, "promotion": description}

        quantities, skus, price, catalog = prepare_order(
            db, request.app.state.promotions, body.items, account_id, code, body.phone)
        if body.expected_total is not None and body.expected_total != price["total"]:
            raise HTTPException(409, "price_changed")
        lines = [
            (order_id, sku, quantity, skus[sku]["price"])
            for sku, quantity in quantities.items()
        ]
        db.execute(
            """INSERT INTO shop_orders (id, account_id, recipient, phone, address, email, total)
               VALUES (%s, %s, %s, %s, %s, %s, %s)""",
            (order_id, account_id, body.recipient, body.phone, body.address, body.email, price["total"]),
        )
        with db.cursor() as cursor:
            cursor.executemany(
                """INSERT INTO shop_order_items (order_id, variant_id, quantity, unit_price, stock_applied)
                   VALUES (%s, %s, %s, %s, true)""",
                lines,
            )
        # variants.stock is shared with the sales agent, which can sell between our check above and here.
        # Sorted, like agent_orders.create_order: orders locking rows in the same order cannot deadlock.
        for sku, quantity in sorted(quantities.items()):
            if db.execute(
                "UPDATE public.variants SET stock = stock - %s WHERE variant_id = %s AND stock >= %s",
                (quantity, sku, quantity),
            ).rowcount == 0:
                raise HTTPException(409, "Insufficient stock")
        if price["promo_id"] or code:
            db.execute(
                """INSERT INTO shop_order_promotions
                   (order_id, account_id, promo_id, requested_code, description, discount)
                   VALUES (%s, %s, %s, %s, %s, %s)""",
                (order_id, account_id, price["promo_id"], code, price["promotion"], price["discount"]),
            )
    if body.email:  # queued after the commit above; runs once the response is sent
        background.add_task(send_confirmation, body.email, {
            "order_id": order_id, "name": body.recipient, "address": body.address,
            "items": [
                {"name": " ".join(filter(None, (catalog[skus[sku]["product_id"]]["name"], skus[sku]["storage"], skus[sku]["color"]))),
                 "qty": quantity, "unit_price": unit_price}
                for _, sku, quantity, unit_price in lines
            ],
            "subtotal": price["subtotal"], "discount": price["discount"], "total": price["total"],
            "promo": code or price["promotion"],
            "fulfillment": "Giao hàng tận nơi", "payment": "Thanh toán khi nhận hàng (COD)",
            "note": "Pocket sẽ gọi điện xác nhận trước khi giao hàng.",
        })
    return {"order_id": order_id, **price}


# Serve the storefront when running Uvicorn directly from this checkout.
public = backend_dir.parent / "front-end" / "public"
if public.is_dir():
    app.mount("/", StaticFiles(directory=public, html=True), name="storefront")
