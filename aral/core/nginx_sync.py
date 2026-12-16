"""Keep nginx routes in sync with the local Xray inbounds.

The panel runs behind nginx on the public port (Railway edge TLS terminates in
front of it).  Every WebSocket / HTTPUpgrade / XHTTP inbound of the local core
needs a matching nginx location that forwards the path to the core port.
This module renders that include file from the database and reloads nginx
when it changes.
"""

from __future__ import annotations

import logging
import os
import shutil
import subprocess
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from aral.config import settings
from aral.db import Inbound

logger = logging.getLogger("aral.nginx")

_BAD_PATH_CHARS = set(" \t\r\n\"'{};$?#%\\")


def _inbound_location(inbound: Inbound) -> tuple[str, str] | None:
    if inbound.is_disabled:
        return None
    # Inbounds on a remote node are served by that node, not by the local edge.
    if inbound.node_id is not None:
        return None
    stream = inbound.stream_settings or {}
    network = str(stream.get("network") or inbound.network or "").lower()
    if network == "ws":
        path = (stream.get("wsSettings") or {}).get("path")
    elif network == "httpupgrade":
        path = (stream.get("httpupgradeSettings") or {}).get("path")
    elif network == "xhttp":
        path = (stream.get("xhttpSettings") or {}).get("path")
    else:
        return None
    path = str(path or "").strip()
    if not path:
        return None
    if not path.startswith("/"):
        path = "/" + path
    if any(ch in _BAD_PATH_CHARS for ch in path):
        return None
    try:
        port = int(inbound.port)
    except (TypeError, ValueError):
        return None
    if not 0 < port < 65536:
        return None
    return network, path


def render_inbounds_inc(inbounds: list[Inbound]) -> str:
    lines = ["# ARAL core paths — generated automatically, do not edit by hand."]
    seen: set[str] = set()
    for inbound in inbounds:
        parsed = _inbound_location(inbound)
        if parsed is None:
            continue
        network, path = parsed
        if path in seen:
            continue
        seen.add(path)
        port = int(inbound.port)
        if network == "xhttp":
            lines.append(
                f"location ^~ {path} {{ proxy_pass http://127.0.0.1:{port}; include /etc/nginx/ws.inc; }}"
            )
        else:
            lines.append(
                f"location = {path} {{ proxy_pass http://127.0.0.1:{port}; include /etc/nginx/ws.inc; }}"
            )
    return "\n".join(lines) + "\n"


def include_path() -> Path:
    return settings.data_dir / "inbounds.inc"


def reload_nginx() -> None:
    if not shutil.which("nginx") or not Path("/run/nginx.pid").exists():
        return
    try:
        test = subprocess.run(["nginx", "-t"], capture_output=True, text=True, timeout=10)
        if test.returncode != 0:
            logger.warning("nginx config test failed: %s", (test.stderr or "").strip()[-400:])
            return
        subprocess.run(["nginx", "-s", "reload"], capture_output=True, timeout=10)
    except Exception:  # noqa: BLE001 - never break the panel because of the edge
        logger.exception("nginx reload failed")


async def sync_inbounds_include(session: AsyncSession) -> bool:
    inbounds = list(
        (await session.execute(select(Inbound).order_by(Inbound.id))).scalars().unique().all()
    )
    content = render_inbounds_inc(inbounds)
    path = include_path()
    try:
        old = path.read_text() if path.exists() else None
        if old == content:
            return False
        tmp = path.with_name("inbounds.inc.tmp")
        tmp.write_text(content)
        os.replace(tmp, path)
    except OSError:
        logger.exception("cannot write nginx include %s", path)
        return False
    reload_nginx()
    return True


__all__ = ["include_path", "reload_nginx", "render_inbounds_inc", "sync_inbounds_include"]
