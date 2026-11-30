import json
import os
import sqlite3
from collections import Counter, defaultdict
from contextlib import asynccontextmanager, closing
from datetime import datetime, timezone
from pathlib import Path
from typing import Annotated, Literal
from uuid import UUID

from fastapi import Depends, FastAPI, HTTPException, Request, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field, StringConstraints

from auth_service.main import database, lifespan as auth_lifespan, router, session
from cart_service.main import router as cart_router
from promotions import price_order, promotion_status, read_promotions

backend_dir = Path(__file__).resolve().parent
data_dir = Path(os.getenv("STORE_DATA_DIR", str(backend_dir / "data" / "source")))
catalog_dir = Path(os.getenv("CATALOG_DIR", str(data_dir / "output")))
Customer = Annotated[dict, Depends(session)]
NonBlank = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]


def read_catalog():
    products = json.loads((catalog_dir / "products.json").read_text(encoding="utf-8-sig"))
    variants = json.loads((catalog_dir / "variants.json").read_text(encoding="utf-8-sig"))
    catalog = {p["product_id"]: p for p in products if p["category"] in {"phone", "accessory"}}
    by_product = defaultdict(list)
    for variant in variants:
        if variant["product_id"] in catalog:
            by_product[variant["product_id"]].append(variant)
    return catalog, by_product


@asynccontextmanager
async def lifespan(app: FastAPI):
    async with auth_lifespan(app):
        app.state.products, app.state.variants = read_catalog()
        app.state.promotions = read_promotions(data_dir / "promotions_sample.sql")
        app.state.policies = {}
        for path in sorted((data_dir / "policies").glob("*.md")):
            markdown = path.read_text(encoding="utf-8-sig")
            title = markdown.splitlines()[0].removeprefix("# ").strip()
            app.state.policies[path.stem] = {"id": path.stem, "title": title, "markdown": markdown}
        app.state.skus = {
            variant["variant_id"]: variant
            for group in app.state.variants.values()
            for variant in group
        }
        with closing(sqlite3.connect(database)) as db, db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS shop_orders (
                    id TEXT PRIMARY KEY, account_id INTEGER NOT NULL,
                    recipient TEXT NOT NULL, phone TEXT NOT NULL, address TEXT NOT NULL,
                    total INTEGER NOT NULL, created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                    email TEXT
                );
                CREATE TABLE IF NOT EXISTS shop_order_items (
                    order_id TEXT NOT NULL REFERENCES shop_orders(id),
                    variant_id TEXT NOT NULL, quantity INTEGER NOT NULL,
                    unit_price INTEGER NOT NULL, PRIMARY KEY (order_id, variant_id)
                );
                CREATE INDEX IF NOT EXISTS shop_items_variant ON shop_order_items(variant_id);
                CREATE TABLE IF NOT EXISTS shop_order_promotions (
                    order_id TEXT PRIMARY KEY REFERENCES shop_orders(id),
                    account_id INTEGER NOT NULL, promo_id TEXT,
                    requested_code TEXT, description TEXT, discount INTEGER NOT NULL
                );
                CREATE INDEX IF NOT EXISTS shop_promotions_usage ON shop_order_promotions(promo_id, account_id);
            """)
            db.execute("BEGIN IMMEDIATE")
            columns = {column[1] for column in db.execute("PRAGMA table_info(shop_orders)")}
            if "email" not in columns:
                db.execute("ALTER TABLE shop_orders ADD COLUMN email TEXT")
        yield


app = FastAPI(title="Pocket Store API", lifespan=lifespan)
app.include_router(router)
app.include_router(cart_router)


class Item(BaseModel):
    variant_id: NonBlank = Field(max_length=100)
    quantity: int = Field(ge=1, le=20)


class Quote(BaseModel):
    items: list[Item] = Field(min_length=1, max_length=50)
    promo_code: str | None = Field(default=None, max_length=40)


class Checkout(Quote):
    order_id: UUID
    recipient: NonBlank = Field(max_length=100)
    phone: str = Field(pattern=r"^\+?[0-9]{9,15}$")
    email: str | None = Field(default=None, max_length=254, pattern=r"^[^\s@]+@[^\s@]+\.[^\s@]+$")
    address: NonBlank = Field(min_length=5, max_length=250)
    expected_total: int | None = Field(default=None, ge=0)


def sold_quantities(db):
    return dict(db.execute(
        "SELECT variant_id, SUM(quantity) FROM shop_order_items GROUP BY variant_id"
    ))


@app.get("/health")
def health():
    return {"status": "ok"}


@app.get("/api/users/me", tags=["User"])
def me(customer: Customer, response: Response):
    response.headers["Cache-Control"] = "no-store"
    return customer


@app.get("/api/products", tags=["Catalog"])
def products(request: Request, response: Response, category: Literal["phone", "accessory", "charger", "all"] = "phone"):
    with closing(sqlite3.connect(database)) as db:
        sold = sold_quantities(db)
    response.headers["Cache-Control"] = "no-store"
    return [
        {
            "product_id": product["product_id"],
            "name": product["name"],
            "brand": product["brand"],
            "category": product["category"],
            "accessory_type": product["attributes"].get("accessory_type"),
            "variants": [
                {**v, "stock": max(0, v["stock"] - sold.get(v["variant_id"], 0))}
                for v in request.app.state.variants[product["product_id"]]
            ],
        }
        for product in request.app.state.products.values()
        if category == "all" or category == product["category"]
        or (category == "charger" and product["attributes"].get("accessory_type") == "charger")
    ]


@app.get("/api/policies", tags=["Policies"])
def policies(request: Request):
    return [{"id": policy["id"], "title": policy["title"]} for policy in request.app.state.policies.values()]


@app.get("/api/policies/{policy_id}", tags=["Policies"])
def policy(policy_id: str, request: Request):
    result = request.app.state.policies.get(policy_id)
    if result is None:
        raise HTTPException(404, "Policy not found")
    return result


@app.get("/api/promotions", tags=["Promotions"])
def promotions(request: Request, response: Response):
    response.headers["Cache-Control"] = "no-store"
    now = datetime.now(timezone.utc)
    return [{**promo, "status": promotion_status(promo, now)} for promo in request.app.state.promotions]


def checked_quantities(db, request, items):
    quantities = Counter()
    for item in items:
        quantities[item.variant_id] += item.quantity
    sold = sold_quantities(db)
    for sku, quantity in quantities.items():
        variant = request.app.state.skus.get(sku)
        if variant is None:
            raise HTTPException(422, "Unknown variant")
        if quantity > 20 or quantity > variant["stock"] - sold.get(sku, 0):
            raise HTTPException(409, "Insufficient stock")
    return quantities


def order_price(db, request, quantities, account_id, code):
    state = request.app.state
    return price_order(db, state.promotions, state.skus, state.products, quantities, account_id, code)


@app.post("/api/orders/quote", tags=["Orders"])
def quote(body: Quote, customer: Customer, request: Request):
    with closing(sqlite3.connect(database)) as db, db:
        db.execute("BEGIN")
        quantities = checked_quantities(db, request, body.items)
        return order_price(db, request, quantities, customer["id"], (body.promo_code or "").strip().upper())


@app.post("/api/orders", status_code=201, tags=["Orders"])
def order(body: Checkout, customer: Customer, request: Request):
    order_id = str(body.order_id)
    code = (body.promo_code or "").strip().upper()

    with closing(sqlite3.connect(database)) as db, db:
        db.execute("BEGIN IMMEDIATE")
        existing = db.execute(
            "SELECT account_id, recipient, phone, address, email, total FROM shop_orders WHERE id = ?",
            (order_id,),
        ).fetchone()
        if existing:
            quantities = Counter()
            for item in body.items:
                quantities[item.variant_id] += item.quantity
            existing_items = dict(db.execute(
                "SELECT variant_id, quantity FROM shop_order_items WHERE order_id = ?", (order_id,)
            ))
            discount, saved_code, promo_id, description = db.execute(
                """SELECT discount, requested_code, promo_id, description
                   FROM shop_order_promotions WHERE order_id = ?""",
                (order_id,),
            ).fetchone() or (0, None, None, None)
            if (existing[:5] != (customer["id"], body.recipient, body.phone, body.address, body.email)
                or existing_items != quantities or (saved_code or "") != code):
                raise HTTPException(409, "Order ID already used")
            return {"order_id": order_id, "total": existing[5], "subtotal": existing[5] + discount,
                    "discount": discount, "promo_id": promo_id, "promotion": description}

        quantities = checked_quantities(db, request, body.items)
        price = order_price(db, request, quantities, customer["id"], code)
        if body.expected_total is not None and body.expected_total != price["total"]:
            raise HTTPException(409, "price_changed")
        lines = [
            (order_id, sku, quantity, request.app.state.skus[sku]["price"])
            for sku, quantity in quantities.items()
        ]
        db.execute(
            """INSERT INTO shop_orders (id, account_id, recipient, phone, address, email, total)
               VALUES (?, ?, ?, ?, ?, ?, ?)""",
            (order_id, customer["id"], body.recipient, body.phone, body.address, body.email, price["total"]),
        )
        db.executemany("INSERT INTO shop_order_items VALUES (?, ?, ?, ?)", lines)
        if price["promo_id"] or code:
            db.execute(
                """INSERT INTO shop_order_promotions
                   (order_id, account_id, promo_id, requested_code, description, discount)
                   VALUES (?, ?, ?, ?, ?, ?)""",
                (order_id, customer["id"], price["promo_id"], code, price["promotion"], price["discount"]),
            )
    return {"order_id": order_id, **price}


# Serve the storefront when running Uvicorn directly from this checkout.
public = backend_dir.parent / "front-end" / "public"
if public.is_dir():
    app.mount("/", StaticFiles(directory=public, html=True), name="storefront")
