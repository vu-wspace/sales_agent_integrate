"""FastAPI Cloud entrypoint (pyproject.toml [tool.fastapi]): the back-end and the storefront it serves, one app.

The app lives in back-end/, a folder name Python cannot import, and its modules import each other by bare name
(`from database import connect`), so back-end/ goes on sys.path. Deploying from the repository root also uploads
front-end/public, which back-end/main.py mounts at "/".
"""
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent / "back-end"))

from main import app  # noqa: E402

# The agent is a second FastAPI Cloud app (agent/cloud_app.py). The storefront calls /chat/* on its own origin, so
# this app forwards them, as the gateway does under Docker Compose. Without AGENT_URL the chatbot answers by keyword.
AGENT_URL = os.getenv("AGENT_URL", "").rstrip("/")
if AGENT_URL:
    import httpx
    from fastapi import APIRouter, Request
    from fastapi.responses import JSONResponse, StreamingResponse
    from starlette.background import BackgroundTask

    # read=120: longest silence allowed between SSE events while the agent works through its LLM fallbacks
    _client = httpx.AsyncClient(timeout=httpx.Timeout(10, read=120))
    _chat = APIRouter()

    async def _forward(path: str, body: bytes):
        upstream = _client.build_request("POST", AGENT_URL + path, content=body, headers={
            "content-type": "application/json", "x-internal-token": os.getenv("INTERNAL_TOKEN", "")})
        try:
            response = await _client.send(upstream, stream=True)
        except httpx.HTTPError as e:
            return JSONResponse({"detail": f"Agent unavailable ({type(e).__name__})"}, status_code=502)
        # aiter_bytes, not aiter_raw: the platform compresses the agent's JSON, and only content-type is passed on
        return StreamingResponse(response.aiter_bytes(), status_code=response.status_code,
                                 media_type=response.headers.get("content-type"),
                                 headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"},
                                 background=BackgroundTask(response.aclose))

    @_chat.post("/chat/stream", include_in_schema=False)
    async def chat_stream(request: Request):
        return await _forward("/chat/stream", await request.body())

    @_chat.post("/chat/session", include_in_schema=False)
    async def chat_session():
        # Empty body, as the gateway: the caller's customer_token is not passed on
        return await _forward("/session", b"{}")

    @_chat.post("/chat/order-placed", include_in_schema=False)
    async def chat_order_placed(request: Request):
        return await _forward("/order/placed", await request.body())

    @_chat.post("/chat/order-cancel", include_in_schema=False)
    async def chat_order_cancel(request: Request):
        return await _forward("/order/cancel", await request.body())

    app.router.routes[0:0] = _chat.routes  # ahead of the storefront mounted at "/", which would answer 405

__all__ = ["app"]
