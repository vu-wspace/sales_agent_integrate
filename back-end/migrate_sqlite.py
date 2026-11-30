"""Copy legacy Pocket data from SQLite to an empty PostgreSQL database."""

import argparse
import json
import sqlite3
from contextlib import ExitStack, closing
from datetime import datetime, timezone
from pathlib import Path

from psycopg import sql
from psycopg.types.json import Jsonb

from database import connect, initialize_schema


AUTH_TABLES = {
    "accounts": ("id", "username", "display_name", "salt", "password_hash"),
    "sessions": ("token_hash", "account_id", "expires_at"),
    "shop_orders": ("id", "account_id", "recipient", "phone", "address", "total", "created_at", "email"),
    "shop_order_items": ("order_id", "variant_id", "quantity", "unit_price"),
    "shop_order_promotions": ("order_id", "account_id", "promo_id", "requested_code", "description", "discount"),
}
CART_TABLES = {"carts": ("cart_key", "revision", "items")}


def read_table(source, table, columns):
    available = {column[1] for column in source.execute(f"PRAGMA table_info({table})")}
    if not available:
        return
    projection = ", ".join(column if column in available or column != "email" else "NULL" for column in columns)
    for row in source.execute(f"SELECT {projection} FROM {table}"):
        if table == "carts":
            yield (*row[:2], Jsonb(json.loads(row[2])))
        elif table == "shop_orders":
            created_at = datetime.fromisoformat(row[6])
            if created_at.tzinfo is None:
                created_at = created_at.replace(tzinfo=timezone.utc)
            yield (*row[:6], created_at, row[7])
        else:
            yield row


def migrate(auth_path, cart_path):
    sources = [(auth_path, AUTH_TABLES), (cart_path, CART_TABLES)]
    counts = {}
    with ExitStack() as stack:
        copies = []
        for path, tables in sources:
            if path is not None:
                source = stack.enter_context(closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)))
                source.execute("BEGIN")
                copies.append((source, tables))

        db = stack.enter_context(connect())
        initialize_schema(db)
        targets = [table for _, tables in copies for table in tables]
        db.execute(sql.SQL("LOCK TABLE {} IN ACCESS EXCLUSIVE MODE").format(
            sql.SQL(", ").join(map(sql.Identifier, targets))
        ))
        for table in targets:
            if db.execute(sql.SQL("SELECT 1 FROM {} LIMIT 1").format(sql.Identifier(table))).fetchone():
                raise ValueError(f"PostgreSQL table {table} already contains data.")
        with db.cursor() as cursor:
            for source, tables in copies:
                for table, columns in tables.items():
                    statement = sql.SQL("INSERT INTO {} ({}) VALUES ({})").format(
                        sql.Identifier(table),
                        sql.SQL(", ").join(map(sql.Identifier, columns)),
                        sql.SQL(", ").join(sql.Placeholder() for _ in columns),
                    )
                    cursor.executemany(statement, read_table(source, table, columns))
                    counts[table] = cursor.rowcount
        if auth_path is not None:
            db.execute("""
                SELECT setval(pg_get_serial_sequence('accounts', 'id'),
                              COALESCE(MAX(id), 1), COUNT(*) > 0)
                FROM accounts
            """)
    return counts


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--auth", type=Path, help="Path to the legacy auth.sqlite3")
    parser.add_argument("--cart", type=Path, help="Path to the legacy cart.sqlite3")
    args = parser.parse_args()
    if not (args.auth or args.cart):
        parser.error("Specify --auth, --cart or both.")
    for table, count in migrate(args.auth, args.cart).items():
        print(f"{table}: {count} rows copied")
