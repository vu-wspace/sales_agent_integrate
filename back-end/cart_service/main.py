import json
import os
import sqlite3
from contextlib import asynccontextmanager, closing
from pathlib import Path
from typing import Annotated

from fastapi import APIRouter, Depends, Header, HTTPException, Response
from pydantic import BaseModel, Field, UUID4

database = Path(os.getenv("CART_DATABASE", Path(__file__).resolve().parents[1] / "data" / "cart.sqlite3"))


@asynccontextmanager
async def lifespan(_app):
    database.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(database)) as db, db:
        db.execute("""
            CREATE TABLE IF NOT EXISTS carts (
                cart_key TEXT PRIMARY KEY,
                revision INTEGER NOT NULL,
                items TEXT NOT NULL
            )
        """)
    yield


router = APIRouter(prefix="/api/cart", tags=["Cart"], lifespan=lifespan)
CartKey = Annotated[UUID4, Header(alias="X-Cart-Key")]


class CartItem(BaseModel):
    variant_id: str = Field(min_length=1, max_length=100)
    quantity: int = Field(ge=1, le=20)


class CartSnapshot(BaseModel):
    revision: int = Field(ge=0)
    items: list[CartItem] = Field(max_length=50)


def private_response(response: Response):
    response.headers["Cache-Control"] = "no-store"


@router.get("", response_model=CartSnapshot, dependencies=[Depends(private_response)])
def get_cart(cart_key: CartKey):
    with closing(sqlite3.connect(database)) as db:
        saved = db.execute(
            "SELECT revision, items FROM carts WHERE cart_key = ?", (str(cart_key),)
        ).fetchone()
    if saved is None:
        return {"revision": 0, "items": []}
    return {"revision": saved[0], "items": json.loads(saved[1])}


@router.put("", response_model=CartSnapshot, dependencies=[Depends(private_response)])
def save_cart(cart_key: CartKey, snapshot: CartSnapshot):
    items = [item.model_dump() for item in snapshot.items]
    if len({item.variant_id for item in snapshot.items}) != len(items):
        raise HTTPException(422, "Duplicate variants")
    with closing(sqlite3.connect(database)) as db, db:
        db.execute("BEGIN IMMEDIATE")
        current = db.execute(
            "SELECT revision FROM carts WHERE cart_key = ?", (str(cart_key),)
        ).fetchone()
        revision = current[0] if current else 0
        if revision != snapshot.revision:
            raise HTTPException(409, "Cart revision changed")
        db.execute(
            """INSERT INTO carts (cart_key, revision, items) VALUES (?, ?, ?)
               ON CONFLICT(cart_key) DO UPDATE SET
                   revision = excluded.revision, items = excluded.items""",
            (str(cart_key), revision + 1, json.dumps(items)),
        )
    return {"revision": revision + 1, "items": items}
