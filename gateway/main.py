"""API gateway: the only service the storefront calls.

/api/*, /docs, /openapi.json  -> back-end (REST)
POST /chat/stream             -> LangGraph agent, its Server-Sent Events streamed back as they arrive
POST /chat/session            -> agent /session with an empty body: greeting and thread_id for a new conversation
POST /chat/order-placed       -> agent /order/placed: thanks after the cart the agent opened was checked out
POST /chat/order-cancel       -> agent /order/cancel: the customer cancelled that checkout

Internal routes (back-end /internal/*, the agent's /order...) are never forwarded. The agent's /session is reached
only through /chat/session, without the caller's body.
"""
import os
from contextlib import asynccontextmanager

import httpx
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, StreamingResponse
from starlette.background import BackgroundTask

BACKEND_URL = os.getenv("BACKEND_URL", "http://back-end:8001")
AGENT_URL = os.getenv("AGENT_URL", "http://agent:8002")
# Not copied between hops: they describe this connection, not the message
HOP_BY_HOP = {"connection", "keep-alive", "transfer-encoding", "te", "trailer", "upgrade", "host", "content-length",
              "proxy-authorization", "proxy-authenticate"}


@asynccontextmanager
async def lifespan(app: FastAPI):
    # read=120: longest silence allowed between SSE events while the agent works through its LLM fallbacks
    app.state.client = httpx.AsyncClient(timeout=httpx.Timeout(10, read=120))
    yield
    await app.state.client.aclose()


app = FastAPI(title="Pocket gateway", lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)


async def forward(request: Request, url: str, json_body: bytes | None = None):
    """Proxy the request to url and stream the answer back. json_body replaces the caller's body."""
    client: httpx.AsyncClient = request.app.state.client
    headers = [(k, v) for k, v in request.headers.items() if k.lower() not in HOP_BY_HOP]
    if json_body is not None:
        headers = [(k, v) for k, v in headers if k.lower() != "content-type"] + [("content-type", "application/json")]
    upstream = client.build_request(
        request.method, url, params=request.query_params,
        content=await request.body() if json_body is None else json_body, headers=headers,
    )
    try:
        response = await client.send(upstream, stream=True)
    except httpx.HTTPError as e:
        return JSONResponse({"detail": f"Upstream unavailable ({type(e).__name__})"}, status_code=502)
    return StreamingResponse(
        response.aiter_raw(), status_code=response.status_code,
        headers={k: v for k, v in response.headers.items() if k.lower() not in HOP_BY_HOP},
        background=BackgroundTask(response.aclose),
    )


@app.get("/health")
def health():
    return {"status": "ok"}


@app.api_route("/api/{path:path}", methods=["GET", "POST", "PUT", "PATCH", "DELETE"])
async def backend_api(path: str, request: Request):
    return await forward(request, f"{BACKEND_URL}/api/{path}")


@app.get("/docs")
@app.get("/openapi.json")
async def backend_docs(request: Request):
    return await forward(request, f"{BACKEND_URL}{request.url.path}")


@app.post("/chat/stream")
async def chat_stream(request: Request):
    return await forward(request, f"{AGENT_URL}/chat/stream")


@app.post("/chat/session")
async def chat_session(request: Request):
    """New conversation: the agent's greeting and its thread_id.
    The storefront sends {}; the caller's body is dropped so the public cannot pass end_thread_id (deletes a
    conversation by id) or customer_token (returning-customer greeting with the customer's name)."""
    response = await forward(request, f"{AGENT_URL}/session", json_body=b"{}")
    response.headers["Cache-Control"] = "no-store"
    return response


@app.post("/chat/order-placed")
async def chat_order_placed(request: Request):
    """The cart the agent opened was checked out: {thread_id, order_id}. The agent reads the order from the back-end
    and thanks the customer. It only writes to that thread."""
    return await forward(request, f"{AGENT_URL}/order/placed")


@app.post("/chat/order-cancel")
async def chat_order_cancel(request: Request):
    """The customer pressed "Hủy đặt hàng" in the chat: {thread_id}. The agent empties that thread's cart and answers
    with a fixed message (no LLM call)."""
    return await forward(request, f"{AGENT_URL}/order/cancel")
