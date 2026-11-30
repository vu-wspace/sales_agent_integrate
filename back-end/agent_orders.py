"""Orders placed through the sales agent's chat (tables customers, orders, order_items from orders.sql).

Moved from agent/orders.py: the agent no longer touches PostgreSQL and calls these through internal_api.py.
Phone numbers and emails are stored encrypted (pii.encrypt) and looked up by HMAC (pii.phone_key, pii.email_key).
"""
import logging
import uuid
from contextlib import contextmanager
from pathlib import Path

from psycopg.rows import dict_row

import agent_promotions as promotions
import pii
from database import connect

log = logging.getLogger(__name__)
EMAIL_STATUSES = ("pending", "sent", "failed", "skipped")


class OrderError(Exception):
    """Message for the customer (out of stock, empty cart...), passed through to the chat as is."""


@contextmanager
def _connect():
    with connect() as conn:
        conn.row_factory = dict_row
        yield conn


def _new_id(prefix: str) -> str:
    # Text keys without a sequence: DH3F9A1C2B (order), KH8E21D0F4 (customer)
    return prefix + uuid.uuid4().hex[:8].upper()


def _item_name(i: dict) -> str:
    return " ".join(filter(None, [i["name"], i.get("storage"), i.get("color")]))


def ensure_tables(db, schema: Path, sample_promotions: Path) -> None:
    """Create the chat-order tables and load the sample promotions (upsert by promo_id, keeps used_count)."""
    db.execute(schema.read_text(encoding="utf-8"))
    if sample_promotions.exists():
        db.execute(sample_promotions.read_text(encoding="utf-8-sig"))


def encrypt_existing() -> int:
    """Encrypt phone/email rows saved before encryption existed. Safe to rerun: only touches unencrypted rows."""
    changed = 0
    with _connect() as conn, conn.transaction():
        for c in conn.execute("SELECT customer_id, phone, email FROM customers "
                              "WHERE phone_hash IS NULL OR phone NOT LIKE 'enc:%%' OR email NOT LIKE 'enc:%%'").fetchall():
            phone, email = pii.decrypt(c["phone"]), pii.decrypt(c["email"])
            conn.execute("UPDATE customers SET phone = %s, phone_hash = %s, email = %s, email_hash = %s "
                         "WHERE customer_id = %s",
                         (pii.encrypt(phone), pii.phone_key(phone) if phone else None, pii.encrypt(email),
                          pii.email_key(email), c["customer_id"]))
            changed += 1
        for o in conn.execute("SELECT order_id, recipient_phone, recipient_email FROM orders "
                              "WHERE recipient_phone NOT LIKE 'enc:%%' OR recipient_email NOT LIKE 'enc:%%'").fetchall():
            conn.execute("UPDATE orders SET recipient_phone = %s, recipient_email = %s WHERE order_id = %s",
                         (pii.encrypt(pii.decrypt(o["recipient_phone"])), pii.encrypt(pii.decrypt(o["recipient_email"])),
                          o["order_id"]))
            changed += 1
    if changed:
        log.warning("Encrypted phone/email on %d older customer/order rows", changed)
    return changed


def quote(cart: list[dict], promo_code: str | None = None) -> dict:
    """Subtotal, discount and total for the order form (customer unknown yet, so per-customer limits are checked
    again in create_order)."""
    if not cart:
        raise OrderError("Giỏ hàng đang trống, anh/chị chọn sản phẩm trước khi đặt hàng giúp em nha.")
    with _connect() as conn:
        return promotions.quote(conn, cart, promo_code)


def create_order(cart: list[dict], name: str, phone: str, address: str, fulfillment_type: str,
                 payment: str, thread_id: str | None = None, email: str | None = None,
                 promo_code: str | None = None) -> str:
    """Save the order in one transaction: take stock (only if enough), upsert the customer by phone number,
    write the order and its items, record promotion use. Nothing is written if any step fails."""
    if not cart:
        raise OrderError("Giỏ hàng đang trống, anh/chị chọn sản phẩm trước khi đặt hàng giúp em nha.")
    order_id = _new_id("DH")
    # Encrypt before the transaction: a missing PII_KEY fails before any stock is taken
    phone_enc, email_enc = pii.encrypt(pii.normalize_phone(phone)), pii.encrypt(email)
    phone_h, email_h = pii.phone_key(phone), pii.email_key(email)
    with _connect() as conn, conn.transaction():
        # Sorted, like website checkout (main.py order): orders locking rows in the same order cannot deadlock
        for i in sorted(cart, key=lambda i: i["variant_id"]):
            done = conn.execute("UPDATE variants SET stock = stock - %s WHERE variant_id = %s AND stock >= %s",
                                (i["quantity"], i["variant_id"], i["quantity"])).rowcount
            if not done:
                raise OrderError(f"{_item_name(i)} không còn đủ hàng. Anh/chị chọn phiên bản khác giúp em nha.")
        # Returning customer (same phone): keep their latest name and address
        found = conn.execute("SELECT customer_id FROM customers WHERE phone_hash = %s ORDER BY created_at LIMIT 1",
                             (phone_h,)).fetchone()
        customer_email, customer_email_h = email_enc, email_h
        if email:
            # Email already belongs to another customer: writing it would break uq_customers_email_hash and the
            # whole order, so it goes on the order only
            owner = conn.execute("SELECT customer_id FROM customers WHERE email_hash = %s LIMIT 1",
                                 (email_h,)).fetchone()
            if owner and not (found and owner["customer_id"] == found["customer_id"]):
                log.info("Order email already belongs to customer %s, not assigned to this customer",
                         owner["customer_id"])
                customer_email = customer_email_h = None
        if found:
            customer_id = found["customer_id"]
            conn.execute("UPDATE customers SET name = %s, default_address = %s, email = COALESCE(%s, email), "
                         "email_hash = COALESCE(%s, email_hash), updated_at = now() WHERE customer_id = %s",
                         (name, address, customer_email, customer_email_h, customer_id))
        else:
            customer_id = _new_id("KH")
            conn.execute("INSERT INTO customers (customer_id, name, phone, phone_hash, default_address, email, email_hash) "
                         "VALUES (%s, %s, %s, %s, %s, %s, %s)",
                         (customer_id, name, phone_enc, phone_h, address, customer_email, customer_email_h))
        # Discount once the customer is known (per-customer limit); promotion rows stay locked until commit
        price = promotions.quote(conn, cart, promo_code, customer_id, lock=True)
        promo = price["promo"]
        conn.execute(
            """INSERT INTO orders (order_id, customer_id, thread_id, recipient_name, recipient_phone, recipient_email,
                                   address, fulfillment_type, payment, subtotal, discount_amount, promo_id, total)
               VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)""",
            (order_id, customer_id, thread_id, name, phone_enc, email_enc, address, fulfillment_type, payment,
             price["subtotal"], price["discount"], promo["promo_id"] if promo else None, price["total"]))
        with conn.cursor() as cur:
            cur.executemany("INSERT INTO order_items (order_id, variant_id, qty, unit_price) VALUES (%s, %s, %s, %s)",
                            [(order_id, i["variant_id"], i["quantity"], i["price"]) for i in cart])
        if promo:
            promotions.record_usage(conn, promo, order_id, customer_id, price["discount"])
    return order_id


def get_order(order_id: str) -> dict | None:
    with _connect() as conn:
        # Recipient comes from the order itself: customers keeps only the latest name per phone number
        order = conn.execute(
            """SELECT o.order_id, o.customer_id, o.recipient_name AS name, o.recipient_phone AS phone,
                      o.recipient_email AS email, o.address, o.fulfillment_type, o.payment, o.subtotal,
                      o.discount_amount, o.total, o.status, p.code AS promo_code, p.description AS promo_description
               FROM orders o LEFT JOIN promotions p ON p.promo_id = o.promo_id
               WHERE o.order_id = %s""", (order_id,)).fetchone()
        if not order:
            return None
        items = conn.execute(
            """SELECT p.name, v.storage, v.color, oi.unit_price, oi.qty
               FROM order_items oi JOIN variants v ON v.variant_id = oi.variant_id
               JOIN products p ON p.product_id = v.product_id
               WHERE oi.order_id = %s ORDER BY oi.unit_price DESC""", (order_id,)).fetchall()
    return {**order, "phone": pii.decrypt(order["phone"]), "email": pii.decrypt(order["email"]), "items": items}


def customer_profile(customer_id: str) -> dict | None:
    """Returning customer for a new chat: name, order count, latest order (id, date, item names).
    No phone, email or address: this goes into the conversation state sent to the LLM.
    None when the customer does not exist or has no orders."""
    with _connect() as conn:
        c = conn.execute(
            """SELECT c.customer_id, c.name, count(o.order_id) AS order_count, max(o.created_at) AS last_at
               FROM customers c JOIN orders o ON o.customer_id = c.customer_id
               WHERE c.customer_id = %s GROUP BY c.customer_id, c.name""", (customer_id,)).fetchone()
        if not c:
            return None
        last = conn.execute(
            """SELECT o.order_id, o.created_at FROM orders o WHERE o.customer_id = %s
               ORDER BY o.created_at DESC LIMIT 1""", (customer_id,)).fetchone()
        items = conn.execute(
            """SELECT p.name, v.storage, v.color, oi.qty FROM order_items oi
               JOIN variants v ON v.variant_id = oi.variant_id JOIN products p ON p.product_id = v.product_id
               WHERE oi.order_id = %s ORDER BY oi.unit_price DESC""", (last["order_id"],)).fetchall()
    return {"customer_id": c["customer_id"], "name": c["name"], "order_count": c["order_count"],
            "last_order": {"order_id": last["order_id"],
                           "date": last["created_at"].strftime("%d/%m/%Y") if last["created_at"] else None,
                           "items": [_item_name(i) for i in items]}}


def set_email_status(order_id: str, status: str) -> None:
    if status not in EMAIL_STATUSES:
        raise ValueError(f"email status must be one of {EMAIL_STATUSES}")
    with _connect() as conn:
        conn.execute("UPDATE orders SET email_status = %s WHERE order_id = %s", (status, order_id))
