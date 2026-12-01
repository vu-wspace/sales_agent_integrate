"""Internal API for the sales agent (LangGraph): catalog for its tools, promotions, chat orders and customers.

Every route needs the X-Internal-Token header to equal INTERNAL_TOKEN. The gateway never forwards /internal/*,
so only services on the compose network can reach it.
"""
import hmac
import os
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Header, HTTPException, Path
from psycopg.rows import dict_row
from pydantic import BaseModel, Field

import agent_orders
import agent_promotions as promotions
import pii
import policies as policy_store
from database import connect


def require_internal_token(x_internal_token: Annotated[str | None, Header()] = None):
    expected = os.getenv("INTERNAL_TOKEN", "")
    if not expected:
        raise HTTPException(503, "Internal API disabled: INTERNAL_TOKEN is not set")
    if not x_internal_token or not hmac.compare_digest(x_internal_token, expected):
        raise HTTPException(401, "Invalid internal token")


# Left out of the public /docs and /openapi.json (proxied by the gateway): no map of the internal API for outsiders
router = APIRouter(prefix="/internal", tags=["Internal"], dependencies=[Depends(require_internal_token)],
                   include_in_schema=False)


class CartItem(BaseModel):
    variant_id: str = Field(min_length=1, max_length=100)
    quantity: int = Field(ge=1, le=20)
    price: int = Field(ge=0)
    name: str = Field(default="", max_length=200)
    storage: str | None = Field(default=None, max_length=100)
    color: str | None = Field(default=None, max_length=100)


class QuoteRequest(BaseModel):
    cart: list[CartItem] = Field(max_length=50)
    promo_code: str | None = Field(default=None, max_length=50)


class OrderRequest(QuoteRequest):
    name: str = Field(min_length=2, max_length=100)
    phone: str = Field(pattern=r"^(0|\+84)\d{9}$")
    address: str = Field(min_length=10, max_length=300)
    email: str | None = Field(default=None, max_length=254)
    fulfillment_type: Literal["delivery"] = "delivery"
    payment: Literal["cod"] = "cod"
    thread_id: str | None = Field(default=None, max_length=100)


class EmailStatus(BaseModel):
    status: Literal[agent_orders.EMAIL_STATUSES]


class PolicyUpdate(BaseModel):
    # First line "# Title" becomes the title, like the seeded .md files
    markdown: str = Field(min_length=3, max_length=100_000, pattern=r"^# \S")


def _rows(db, sql, params=()):
    with db.cursor(row_factory=dict_row) as cursor:
        return cursor.execute(sql, params).fetchall()


def _customer_errors(call):
    """Run an order operation; customer-facing problems become 409 with the message, key problems 503."""
    try:
        return call()
    except (agent_orders.OrderError, promotions.PromoError) as e:
        raise HTTPException(409, str(e))
    except pii.PiiKeyError as e:
        raise HTTPException(503, str(e))


@router.get("/catalog")
def catalog():
    """Whole catalog for the agent's tools (a few dozen products): products, variants with live stock, compatibility."""
    with connect() as db:
        db.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ")
        return {
            "products": _rows(db, "SELECT product_id, name, brand, category, description, attributes FROM products"),
            "variants": _rows(db, "SELECT variant_id, product_id, color, storage, price, stock FROM variants"),
            "compatibility": _rows(db, "SELECT accessory_id, phone_id FROM compatibility"),
        }


@router.get("/promotions/active")
def active_promotions(product_id: str | None = None):
    """Running promotions, each with `text` (one line for the agent); only those covering product_id if given."""
    with connect() as db:
        db.row_factory = dict_row
        promos = promotions.active(db)
        if product_id:
            item = db.execute("SELECT product_id, brand, category FROM products WHERE product_id = %s",
                              (product_id,)).fetchone()
            if not item:
                raise HTTPException(404, "Unknown product")
            promos = [p for p in promos if promotions.applies_to(p, item)]
    return [{**p, "text": promotions.describe(p)} for p in promos]


@router.post("/agent-orders/quote")
def quote(body: QuoteRequest):
    price = _customer_errors(lambda: agent_orders.quote([i.model_dump() for i in body.cart], body.promo_code))
    promo = price["promo"]
    return {"subtotal": price["subtotal"], "discount": price["discount"], "total": price["total"],
            "promo_label": promotions.label(promo), "promo_text": promotions.describe(promo) if promo else None}


@router.post("/agent-orders", status_code=201)
def create_order(body: OrderRequest):
    order_id = _customer_errors(lambda: agent_orders.create_order(
        [i.model_dump() for i in body.cart], body.name, body.phone, body.address, body.fulfillment_type,
        body.payment, thread_id=body.thread_id, email=body.email, promo_code=body.promo_code))
    return {"order_id": order_id}


@router.get("/agent-orders/{order_id}")
def get_order(order_id: str):
    order = _customer_errors(lambda: agent_orders.get_order(order_id))
    if not order:
        raise HTTPException(404, "Order not found")
    return order


@router.get("/shop-orders/{order_id}")
def get_shop_order(order_id: UUID):
    """A website order (POST /api/orders): the chat's cart opens the site cart, and the agent thanks the customer
    once the storefront reports the order. Stock was already taken by that order; the agent reads it live."""
    with connect() as db:
        row = db.execute(
            """SELECT o.recipient, o.total, COALESCE(SUM(i.quantity), 0)
               FROM shop_orders o LEFT JOIN shop_order_items i ON i.order_id = o.id
               WHERE o.id = %s GROUP BY o.id""",
            (str(order_id),),
        ).fetchone()
    if row is None:
        raise HTTPException(404, "Order not found")
    return {"order_id": str(order_id), "recipient": row[0], "total": row[1], "units": row[2]}


@router.put("/agent-orders/{order_id}/email-status", status_code=204)
def set_email_status(order_id: str, body: EmailStatus):
    agent_orders.set_email_status(order_id, body.status)


@router.get("/customers/{customer_id}/profile")
def customer_profile(customer_id: str):
    """null when the customer is unknown or has no orders."""
    return agent_orders.customer_profile(customer_id)


@router.get("/policies")
def all_policies():
    """Every policy with its markdown: what the agent loads into its vector store."""
    with connect() as db:
        return policy_store.list_policies(db, with_markdown=True)


@router.put("/policies/{policy_id}")
def update_policy(policy_id: Annotated[str, Path(pattern=r"^[a-z0-9-]{1,64}$")], body: PolicyUpdate):
    """Create or replace a policy, then announce it on RabbitMQ so the agent reloads its vectors.
    published=false: saved but not announced; the agent picks it up when it next (re)connects to RabbitMQ."""
    with connect() as db:
        saved = policy_store.save_policy(db, policy_id, body.markdown)
    return {**saved, "published": policy_store.publish_update(policy_id)}
