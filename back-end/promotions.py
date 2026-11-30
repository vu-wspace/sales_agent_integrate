import sqlite3
from contextlib import closing
from datetime import datetime, timezone

from fastapi import HTTPException


def read_promotions(path):
    # Load the repository's PostgreSQL seed into an isolated, temporary SQLite database.
    with closing(sqlite3.connect(":memory:")) as db:
        db.row_factory = sqlite3.Row
        db.executescript("""
            CREATE TABLE promotions (
                promo_id TEXT PRIMARY KEY, code TEXT, description TEXT,
                discount_type TEXT, value INTEGER, max_discount INTEGER,
                min_order INTEGER, scope TEXT, scope_value TEXT,
                starts_at TEXT, ends_at TEXT, usage_limit INTEGER,
                per_customer_limit INTEGER
            );
        """)
        seed = path.read_text(encoding="utf-8-sig")
        db.executescript(seed.replace("INSERT INTO public.promotions", "INSERT INTO promotions", 1))
        promotions = [dict(row) for row in db.execute("SELECT * FROM promotions ORDER BY promo_id")]
    for promo in promotions:
        for field in ("starts_at", "ends_at"):
            promo[field] = datetime.fromisoformat(promo[field]).isoformat()
    return promotions


def promotion_status(promo, now):
    if now < datetime.fromisoformat(promo["starts_at"]):
        return "upcoming"
    if now > datetime.fromisoformat(promo["ends_at"]):
        return "expired"
    return "active"


def price_order(db, promotions, skus, products, quantities, account_id, code):
    subtotal = sum(skus[sku]["price"] * quantity for sku, quantity in quantities.items())
    now = datetime.now(timezone.utc)
    best_discount = 0
    best = None
    if code:
        candidates = [promo for promo in promotions if promo["code"] == code]
        if not candidates:
            raise HTTPException(422, "promo_unknown")
    else:
        candidates = [promo for promo in promotions if not promo["code"]]

    for promo in candidates:
        reason = promotion_status(promo, now)
        if reason != "active":
            if code:
                raise HTTPException(422, f"promo_{reason}")
            continue
        eligible = sum(
            skus[sku]["price"] * quantity
            for sku, quantity in quantities.items()
            if promo["scope"] == "all"
            or (promo["scope"] == "product" and skus[sku]["product_id"] == promo["scope_value"])
            or (promo["scope"] in {"brand", "category"}
                and products[skus[sku]["product_id"]][promo["scope"]] == promo["scope_value"])
        )
        if not eligible or subtotal < promo["min_order"]:
            if code:
                raise HTTPException(422, "promo_ineligible")
            continue
        used, used_by_customer = db.execute(
            """SELECT COUNT(*), COUNT(CASE WHEN account_id = ? THEN 1 END)
               FROM shop_order_promotions WHERE promo_id = ?""",
            (account_id, promo["promo_id"]),
        ).fetchone()
        if ((promo["usage_limit"] is not None and used >= promo["usage_limit"])
            or (promo["per_customer_limit"] is not None and used_by_customer >= promo["per_customer_limit"])):
            if code:
                raise HTTPException(422, "promo_limit")
            continue

        discount = promo["value"] if promo["discount_type"] == "fixed" else eligible * promo["value"] // 100
        discount = min(discount, eligible)
        if promo["max_discount"] is not None:
            discount = min(discount, promo["max_discount"])
        if discount > best_discount:
            best_discount, best = discount, promo

    return {
        "subtotal": subtotal,
        "discount": best_discount,
        "total": subtotal - best_discount,
        "promo_id": best["promo_id"] if best else None,
        "promotion": best["description"] if best else None,
    }
