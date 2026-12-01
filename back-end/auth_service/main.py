import hashlib
import secrets
import time
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Response
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel, Field

from database import connect

bearer = HTTPBearer(auto_error=False)
SessionToken = Annotated[HTTPAuthorizationCredentials | None, Depends(bearer)]
SESSION_SECONDS = 3600


router = APIRouter(prefix="/api/auth", tags=["Auth"])


class Login(BaseModel):
    username: str = Field(min_length=3, max_length=32, pattern=r"^[a-zA-Z0-9_]+$")
    password: str = Field(min_length=8, max_length=128)


class Registration(Login):
    display_name: str = Field(min_length=1, max_length=60, pattern=r"\S")


def hash_password(password: str, salt: bytes) -> bytes:
    return hashlib.scrypt(password.encode(), salt=salt, n=2**16, r=8, p=2, maxmem=128 * 1024**2)


def token_digest(token: str) -> bytes:
    return hashlib.sha256(token.encode()).digest()


@router.post("/register", status_code=201)
def register(body: Registration):
    salt = secrets.token_bytes(16)
    password_hash = hash_password(body.password, salt)
    with connect() as db:
        result = db.execute(
            """INSERT INTO accounts (username, display_name, salt, password_hash)
               VALUES (%s, %s, %s, %s) ON CONFLICT(username) DO NOTHING""",
            (body.username.lower(), body.display_name.strip(), salt, password_hash),
        )
        if result.rowcount == 0:
            raise HTTPException(409, "Username already exists")
    return {"username": body.username.lower()}


@router.post("/login")
def login(body: Login, response: Response):
    with connect() as db:
        account = db.execute(
            "SELECT id, salt, password_hash FROM accounts WHERE username = %s",
            (body.username.lower(),),
        ).fetchone()
        salt = account[1] if account else bytes(16)
        expected = account[2] if account else bytes(64)
        matches = secrets.compare_digest(hash_password(body.password, salt), expected)
        if not account or not matches:
            raise HTTPException(401, "Invalid credentials")
        token = secrets.token_urlsafe(32)
        now = int(time.time())
        db.execute("DELETE FROM sessions WHERE expires_at <= %s", (now,))
        db.execute(
            "INSERT INTO sessions (token_hash, account_id, expires_at) VALUES (%s, %s, %s)",
            (token_digest(token), account[0], now + SESSION_SECONDS),
        )
    response.headers["Cache-Control"] = "no-store"
    return {"access_token": token, "token_type": "bearer", "expires_in": SESSION_SECONDS}


@router.post("/logout", status_code=204)
def logout(token: SessionToken):
    if token:
        with connect() as db:
            db.execute("DELETE FROM sessions WHERE token_hash = %s", (token_digest(token.credentials),))


def optional_session(token: SessionToken):
    """The signed-in account, or None for a guest. A token that is sent but invalid or expired is still a 401,
    so the browser drops its stale session instead of silently ordering as a guest."""
    return session(token) if token else None


def session(token: SessionToken):
    if token:
        with connect() as db:
            account = db.execute(
                """SELECT accounts.id, username, display_name
                   FROM accounts JOIN sessions ON accounts.id = sessions.account_id
                   WHERE token_hash = %s AND expires_at > %s""",
                (token_digest(token.credentials), int(time.time())),
            ).fetchone()
        if account:
            return {"id": account[0], "username": account[1], "display_name": account[2]}
    raise HTTPException(401, "Invalid or expired session", headers={"WWW-Authenticate": "Bearer"})
