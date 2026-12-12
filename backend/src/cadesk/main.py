"""Entry point: `uvicorn cadesk.main:app` (or `python -m cadesk`)."""

from __future__ import annotations

import logging
import os
from pathlib import Path

from cadesk.config import load_settings
from cadesk.container import build_container
from cadesk.doors.rest import create_app
from cadesk.seed import seed_demo

logging.basicConfig(level=os.environ.get("LOG_LEVEL", "INFO"), format="%(levelname)s %(name)s: %(message)s")

settings = load_settings()
container = build_container(settings)
if settings.seed_demo:
    seed_demo(container)

_default_static = Path(__file__).resolve().parents[3] / "frontend" / "dist"
app = create_app(container, static_dir=os.environ.get("STATIC_DIR", str(_default_static)))
