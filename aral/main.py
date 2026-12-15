from __future__ import annotations

import asyncio
import logging
import socket
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles

from aral import __version__
from aral.api import admin_router, agent_router, network_router, sub_router, user_router
from aral.api.admin_api import ensure_defaults
from aral.config import settings
from aral.core.autoboot import auto_bootstrap, learn_domain, valid_public_host
from aral.core.xray import refresh_local_config
from aral.core.xray_process import xray_process
from aral.db import SessionLocal, init_db
from aral.scheduler import scheduler_loop

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
logger = logging.getLogger("aral")

WEB_DIR = Path(__file__).resolve().parent.parent / "web"

_last_learned_host: str | None = None


@asynccontextmanager
async def lifespan(app: FastAPI):
    await init_db()
    async with SessionLocal() as session:
        await ensure_defaults(session)
        await auto_bootstrap(session)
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

    @app.middleware("http")
    async def learn_public_domain(request, call_next):
        """Learn the public domain from real visits (works when no platform env var exists)."""
        global _last_learned_host
        host = ""
        for header in ("host", "x-forwarded-host", "origin", "referer"):
            host = valid_public_host(request.headers.get(header))
            if host:
                break
        if host and host != _last_learned_host:
            _last_learned_host = host
            try:
                async with SessionLocal() as session:
                    await learn_domain(session, host)
            except Exception:  # noqa: BLE001 - never break requests because of domain learning
                logger.exception("domain learning failed")
        return await call_next(request)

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


def _bind_socket(host: str, port: int) -> socket.socket:
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    sock.bind((host, port))
    sock.listen(2048)
    sock.setblocking(False)
    return sock


async def _serve() -> None:
    import uvicorn

    config = uvicorn.Config(
        "aral.main:app",
        host=settings.host,
        port=settings.port,
        proxy_headers=settings.trusted_proxy_headers,
        forwarded_allow_ips="*" if settings.trusted_proxy_headers else "127.0.0.1",
        log_level="debug" if settings.debug else "info",
    )
    server = uvicorn.Server(config)

    # Railway may inject PORT, or ask for 8080/8000. Listen on all common choices
    # so the domain works no matter which target port was set.
    wanted = [settings.port]
    for extra in (8080, 8000):
        if extra not in wanted:
            wanted.append(extra)
    sockets: list[socket.socket] = []
    for port in wanted:
        try:
            sockets.append(_bind_socket(settings.host, port))
            logger.info("listening on %s:%s", settings.host, port)
        except OSError as exc:
            logger.warning("cannot listen on %s:%s (%s)", settings.host, port, exc)
    if not sockets:
        raise SystemExit("[aral] no free port to listen on")
    await server.serve(sockets=sockets)


def run() -> None:
    asyncio.run(_serve())


if __name__ == "__main__":
    run()
