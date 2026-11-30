from typing import Annotated

from fastapi import APIRouter, Depends, Header, HTTPException, Response
from pydantic import BaseModel, Field, UUID4
from psycopg.types.json import Jsonb

from database import connect


router = APIRouter(prefix="/api/cart", tags=["Cart"])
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
    with connect() as db:
        saved = db.execute(
            "SELECT revision, items FROM carts WHERE cart_key = %s", (str(cart_key),)
        ).fetchone()
    if saved is None:
        return {"revision": 0, "items": []}
    return {"revision": saved[0], "items": saved[1]}


@router.put("", response_model=CartSnapshot, dependencies=[Depends(private_response)])
def save_cart(cart_key: CartKey, snapshot: CartSnapshot):
    items = [item.model_dump() for item in snapshot.items]
    if len({item.variant_id for item in snapshot.items}) != len(items):
        raise HTTPException(422, "Duplicate variants")
    with connect() as db:
        if snapshot.revision == 0:
            saved = db.execute(
                """INSERT INTO carts (cart_key, revision, items) VALUES (%s, 1, %s)
                   ON CONFLICT (cart_key) DO NOTHING RETURNING revision""",
                (str(cart_key), Jsonb(items)),
            ).fetchone()
        else:
            saved = db.execute(
                """UPDATE carts SET revision = revision + 1, items = %s
                   WHERE cart_key = %s AND revision = %s RETURNING revision""",
                (Jsonb(items), str(cart_key), snapshot.revision),
            ).fetchone()
        if saved is None:
            raise HTTPException(409, "Cart revision changed")
    return {"revision": saved[0], "items": items}
