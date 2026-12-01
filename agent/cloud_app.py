"""FastAPI Cloud entrypoint for the agent (agent/pyproject.toml [tool.fastapi]); deploy with `fastapi deploy` from agent/.

The code imports itself as the package `phone_sales` (the Dockerfile copies this folder to src/phone_sales), so this
folder is registered under that name. Cloud defaults, which the app's environment variables override: Gemini
embeddings instead of torch (pyproject.toml leaves torch out), and no RabbitMQ.
"""
import importlib.util
import os
import secrets
import sys
from pathlib import Path

os.environ.setdefault("EMBEDDINGS", "google")
os.environ.setdefault("RABBITMQ_URL", "")

_here = Path(__file__).resolve().parent
_spec = importlib.util.spec_from_file_location("phone_sales", _here / "__init__.py",
                                               submodule_search_locations=[str(_here)])
sys.modules["phone_sales"] = _package = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_package)

from fastapi import Request  # noqa: E402
from fastapi.responses import JSONResponse  # noqa: E402

from phone_sales.api import app  # noqa: E402
from phone_sales.config import INTERNAL_TOKEN  # noqa: E402


@app.middleware("http")
async def only_the_back_end(request: Request, call_next):
    # The agent has a public URL here. Only the back-end, which rate-limits /chat/*, may call it: the agent's own
    # /order and /chat would otherwise skip those limits. /health stays open for the platform's checks.
    token = request.headers.get("x-internal-token", "").encode()
    if request.url.path != "/health" and not (INTERNAL_TOKEN and secrets.compare_digest(token, INTERNAL_TOKEN.encode())):
        return JSONResponse({"detail": "Forbidden"}, status_code=403)
    return await call_next(request)


__all__ = ["app"]
