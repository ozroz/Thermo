"""FastAPI application entry point for the host service."""
from __future__ import annotations

import os
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import RedirectResponse
from fastapi.staticfiles import StaticFiles

from . import db
from .api import router

STATIC_DIR = Path(__file__).parent / "static"


@asynccontextmanager
async def lifespan(app: FastAPI):
    db.init_db()
    # Establish a persistent timeline origin on first ever run so the chart/CSV
    # "seconds since capture" is stable across refreshes (only Capture resets it).
    db.ensure_capture_start()
    yield
    db.close_db()


app = FastAPI(title="Thermo TC-08 Logger", lifespan=lifespan)

# LAN-only convenience: allow the dashboard to call the API from any origin on
# the local network. NOT for public exposure (see README security note).
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(router)


@app.get("/healthz")
def healthz() -> dict:
    return {"ok": True}


if STATIC_DIR.is_dir():
    app.mount("/", StaticFiles(directory=str(STATIC_DIR), html=True), name="static")
else:  # pragma: no cover - static dir always present in normal runs
    @app.get("/")
    def index() -> RedirectResponse:
        return RedirectResponse(url="/docs")


def main() -> None:
    import uvicorn

    port = int(os.environ.get("HOST_PORT", "8000"))
    uvicorn.run(app, host="0.0.0.0", port=port)


if __name__ == "__main__":
    main()
