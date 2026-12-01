"""FastAPI Cloud entrypoint (pyproject.toml [tool.fastapi]): the back-end and the storefront it serves, one app.

The app lives in back-end/, a folder name Python cannot import, and its modules import each other by bare name
(`from database import connect`), so back-end/ goes on sys.path. Deploying from the repository root also uploads
front-end/public, which back-end/main.py mounts at "/".
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent / "back-end"))

from main import app  # noqa: E402

__all__ = ["app"]
