from __future__ import annotations

import asyncio
import logging
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles

from aral import __version__
from aral.api import admin_router, agent_router, network_router, sub_router, user_router
from aral.api.admin_api import ensure_defaults
from aral.config import settings
from aral.core.xray import refresh_local_config
from aral.core.xray_process import xray_process
from aral.db import SessionLocal, init_db
from aral.scheduler import scheduler_loop

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
logger = logging.getLogger("aral")

WEB_DIR = Path(__file__).resolve().parent.parent / "web"


@asynccontextmanager
async def lifespan(app: FastAPI):
    await init_db()
    async with SessionLocal() as session:
        await ensure_defaults(session)
        await refresh_local_config(session)
    xray_process.ensure()
    task = asyncio.create_task(scheduler_loop())
    try:
        yield
    finally:
        task.cancel()
        try:
            await task
        except asyncio.CancelledError:
            pass
        xray_process.stop()


def create_app() -> FastAPI:
    app = FastAPI(
        title="ARAL Panel",
        version=__version__,
        lifespan=lifespan,
        docs_url="/api/docs" if settings.debug else None,
        redoc_url=None,
        openapi_url="/api/openapi.json" if settings.debug else None,
    )

    app.include_router(admin_router)
    app.include_router(network_router)
    app.include_router(user_router)
    app.include_router(sub_router)
    app.include_router(agent_router)

    @app.get("/health")
    async def health():
        return {"status": "ok", "version": __version__, "xray": xray_process.running}

    if WEB_DIR.exists():
        app.mount("/", StaticFiles(directory=str(WEB_DIR), html=True), name="web")

    return app


app = create_app()


def run() -> None:
    import uvicorn

    uvicorn.run(
        "aral.main:app",
        host=settings.host,
        port=settings.port,
        proxy_headers=settings.trusted_proxy_headers,
        forwarded_allow_ips="*" if settings.trusted_proxy_headers else "127.0.0.1",
        log_level="debug" if settings.debug else "info",
    )


if __name__ == "__main__":
    run()
