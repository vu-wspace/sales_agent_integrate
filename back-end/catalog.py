import json
from collections import defaultdict

from psycopg.rows import dict_row
from psycopg.types.json import Json


def seed_catalog(db, source):
    # Keep an existing PostgreSQL catalog, including edits made after the first import.
    if db.execute("SELECT 1 FROM public.products LIMIT 1").fetchone():
        return

    def rows(name):
        return json.loads((source / f"{name}.json").read_text(encoding="utf-8-sig"))

    with db.cursor() as cursor:
        cursor.executemany(
            """INSERT INTO public.products (product_id, name, brand, category, description, attributes)
               VALUES (%(product_id)s, %(name)s, %(brand)s, %(category)s, %(description)s, %(attributes)s)""",
            ({**p, "attributes": Json(p["attributes"])} for p in rows("products")),
        )
        cursor.executemany(
            """INSERT INTO public.variants (variant_id, product_id, color, storage, price, stock)
               VALUES (%(variant_id)s, %(product_id)s, %(color)s, %(storage)s, %(price)s, %(stock)s)""",
            rows("variants"),
        )
        cursor.executemany(
            """INSERT INTO public.compatibility (accessory_id, phone_id)
               VALUES (%(accessory_id)s, %(phone_id)s) ON CONFLICT DO NOTHING""",
            rows("compatibility"),
        )


def read_catalog(db, variant_ids=None):
    with db.cursor(row_factory=dict_row) as cursor:
        if variant_ids is None:
            variants = cursor.execute("""
                SELECT variant_id, product_id, color, storage, price, stock
                FROM public.variants ORDER BY variant_id
            """).fetchall()
            products = cursor.execute("""
                SELECT product_id, name, brand, category, attributes->>'accessory_type' AS accessory_type
                FROM public.products WHERE category IN ('phone', 'accessory') ORDER BY product_id
            """).fetchall()
        else:
            variants = cursor.execute("""
                SELECT variant_id, product_id, color, storage, price, stock
                FROM public.variants WHERE variant_id = ANY(%s)
            """, (variant_ids,)).fetchall()
            products = cursor.execute("""
                SELECT product_id, name, brand, category, attributes->>'accessory_type' AS accessory_type
                FROM public.products WHERE product_id = ANY(%s) AND category IN ('phone', 'accessory')
            """, ([variant["product_id"] for variant in variants],)).fetchall()

    catalog = {product["product_id"]: product for product in products}
    by_product = defaultdict(list)
    for variant in variants:
        if variant["product_id"] in catalog:
            by_product[variant["product_id"]].append(variant)
    return catalog, by_product
