"""Railway clean-IP scanner.

Inspired by Railynx (CuteMeowl) and NightLine-Railway (youdidking): Railway's
``*.up.railway.app`` domain can be slow or filtered, while the plain edge IP
range behind it is often clean.  For a VLESS WebSocket link every candidate IP
is probed end to end:

  1. TCP connect to the candidate IP on the link's port (443)
  2. TLS handshake with SNI = link domain and ALPN http/1.1
  3. WebSocket upgrade on the link path with ``Host: <domain>`` (expect 101)
  4. VLESS request to www.google.com:80 + ``GET /generate_204``
  5. success only when the answer contains ``HTTP/1.1 204`` / ``204 No Content``

Each IP needs three successful probes in a row (60 ms apart); the latency is
their mean.  Other VLESS transports only get a TCP + TLS latency probe.
"""

from __future__ import annotations

import asyncio
import base64
import ipaddress
import os
import ssl
import time
import uuid as uuid_mod
from typing import Any
from urllib.parse import parse_qs, unquote, urlsplit

DEFAULT_CIDR = "69.46.46.0/24"
DEFAULT_CONCURRENCY = 12
MAX_CONCURRENCY = 32
MAX_HOSTS = 1024
ROUNDS = 3
GAP_SECONDS = 0.06
STEP_TIMEOUT = 2.4
PROBE_TIMEOUT = 6.0
VLESS_DEST_HOST = "www.google.com"
VLESS_DEST_PORT = 80
MAX_APPLY_IPS = 20

PROBE_REQUEST = (
    "GET /generate_204 HTTP/1.1\r\n"
    "Host: www.google.com\r\n"
    "User-Agent: v2rayN\r\n"
    "Connection: close\r\n"
    "\r\n"
).encode()


def parse_vless_link(raw: str) -> dict[str, Any]:
    """Read the connection details a scan needs from a ``vless://`` link."""
    text = str(raw or "").strip()
    if not text.lower().startswith("vless://"):
        raise ValueError("فقط لینک vless:// قابل اسکن است")
    try:
        parts = urlsplit(text)
        port = parts.port or 443
    except ValueError:
        raise ValueError("لینک معتبر نیست") from None
    uid = unquote(parts.username or "")
    try:
        uuid_mod.UUID(uid)
    except ValueError:
        raise ValueError("UUID لینک معتبر نیست") from None
    query = {k.lower(): v[-1] for k, v in parse_qs(parts.query, keep_blank_values=True).items()}
    address = (parts.hostname or "").lower()
    if not address:
        raise ValueError("آدرس لینک خالی است")
    ntype = (query.get("type") or "ws").lower()
    security = (query.get("security") or "tls").lower()
    if security != "tls":
        raise ValueError("اسکن فقط برای لینک‌های TLS است")
    host = (query.get("host") or query.get("sni") or address).lower()
    sni = (query.get("sni") or host).lower()
    path = query.get("path") or "/"
    if not path.startswith("/"):
        path = "/" + path
    return {
        "raw": text,
        "uuid": uid,
        "address": address,
        "port": port,
        "domain": host,
        "host": host,
        "sni": sni,
        "path": path,
        "security": security,
        "type": ntype,
        "mode": "full" if ntype == "ws" else "ping",
        "fp": (query.get("fp") or "chrome").lower(),
        "name": unquote(parts.fragment or "").strip() or "ARAL",
    }


def expand_cidr(text: str | None, cap: int = MAX_HOSTS) -> list[str]:
    value = str(text or "").strip()
    if not value:
        raise ValueError("رنج آی‌پی را وارد کنید")
    try:
        network = ipaddress.ip_network(value, strict=False)
    except ValueError:
        raise ValueError("رنج باید مثل 69.46.46.0/24 یا یک IP باشد") from None
    if network.version != 4:
        raise ValueError("فقط IPv4 پشتیبانی می‌شود")
    if network.prefixlen < 8:
        raise ValueError("رنج نباید بزرگ‌تر از /8 باشد")
    hosts = [str(ip) for ip in network.hosts()]
    if not hosts:
        hosts = [str(network.network_address)]
    if len(hosts) > cap:
        raise ValueError(f"رنج خیلی بزرگ است ({len(hosts)} آدرس، حداکثر {cap})")
    return hosts


def _ssl_context() -> ssl.SSLContext:
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    ctx.check_hostname = False
    ctx.verify_mode = ssl.CERT_NONE
    ctx.set_alpn_protocols(["http/1.1"])
    return ctx


_SSL_CONTEXT = _ssl_context()


def _vless_header(uuid_text: str, host: str, port: int) -> bytes:
    uid = uuid_mod.UUID(uuid_text).bytes
    host_bytes = host.encode()
    return bytes([0]) + uid + bytes([0, 1]) + port.to_bytes(2, "big") + bytes([2, len(host_bytes)]) + host_bytes


def _ws_frame(payload: bytes) -> bytes:
    mask = os.urandom(4)
    size = len(payload)
    if size < 126:
        head = bytes([0x82, 0x80 | size])
    elif size < 65536:
        head = bytes([0x82, 0x80 | 126]) + size.to_bytes(2, "big")
    else:
        head = bytes([0x82, 0x80 | 127]) + size.to_bytes(8, "big")
    masked = bytes(byte ^ mask[index % 4] for index, byte in enumerate(payload))
    return head + mask + masked


def _ws_upgrade(host: str, path: str) -> bytes:
    key = base64.b64encode(os.urandom(16)).decode()
    clean_path = path if path.startswith("/") else "/" + path
    return (
        f"GET {clean_path} HTTP/1.1\r\n"
        f"Host: {host}\r\n"
        "Upgrade: websocket\r\n"
        "Connection: Upgrade\r\n"
        f"Sec-WebSocket-Key: {key}\r\n"
        "Sec-WebSocket-Version: 13\r\n"
        "User-Agent: Mozilla/5.0\r\n"
        "\r\n"
    ).encode()


async def _read_until(reader: asyncio.StreamReader, marker: bytes, limit: int) -> bytes:
    buf = b""
    while len(buf) < limit:
        chunk = await reader.read(1024)
        if not chunk:
            break
        buf += chunk
        if marker in buf:
            break
    return buf


async def _read_until_204(reader: asyncio.StreamReader, timeout: float) -> bytes:
    buf = b""
    deadline = time.monotonic() + timeout
    while len(buf) < 8192:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            break
        try:
            chunk = await asyncio.wait_for(reader.read(1024), remaining)
        except (asyncio.TimeoutError, TimeoutError, OSError, ssl.SSLError):
            break
        if not chunk:
            break
        buf += chunk
        if b"HTTP/1.1 204" in buf or b"204 No Content" in buf:
            break
    return buf


async def _probe_once(parsed: dict[str, Any], ip: str) -> tuple[bool, int, str]:
    started = time.perf_counter()
    writer: asyncio.StreamWriter | None = None
    try:
        async with asyncio.timeout(PROBE_TIMEOUT):
            reader, writer = await asyncio.wait_for(
                asyncio.open_connection(ip, parsed["port"]), STEP_TIMEOUT
            )
            await asyncio.wait_for(
                writer.start_tls(_SSL_CONTEXT, server_hostname=parsed["sni"]), STEP_TIMEOUT
            )
            if parsed["mode"] == "ping":
                latency = max(1, int((time.perf_counter() - started) * 1000))
                return True, latency, ""
            writer.write(_ws_upgrade(parsed["host"], parsed["path"]))
            await writer.drain()
            header = await asyncio.wait_for(_read_until(reader, b"\r\n\r\n", 4096), STEP_TIMEOUT)
            first_line = header.split(b"\r\n", 1)[0]
            if b" 101" not in first_line:
                return False, 0, "upgrade failed"
            payload = (
                _vless_header(parsed["uuid"], VLESS_DEST_HOST, VLESS_DEST_PORT) + PROBE_REQUEST
            )
            writer.write(_ws_frame(payload))
            await writer.drain()
            data = await _read_until_204(reader, STEP_TIMEOUT)
            if b"HTTP/1.1 204" in data or b"204 No Content" in data:
                latency = max(1, int((time.perf_counter() - started) * 1000))
                return True, latency, ""
            return False, 0, "no 204"
    except (asyncio.TimeoutError, TimeoutError):
        return False, 0, "timeout"
    except (OSError, ssl.SSLError) as exc:
        return False, 0, type(exc).__name__
    except asyncio.CancelledError:
        raise
    finally:
        if writer is not None:
            try:
                writer.close()
            except Exception:  # noqa: BLE001 - best effort cleanup
                pass


async def _probe_thrice(
    parsed: dict[str, Any], ip: str, is_cancelled
) -> tuple[bool, int, str, list[int]]:
    latencies: list[int] = []
    for index in range(ROUNDS):
        if is_cancelled():
            return False, 0, "cancelled", latencies
        ok, latency, reason = await _probe_once(parsed, ip)
        if not ok:
            return False, 0, reason, latencies
        latencies.append(latency)
        if index < ROUNDS - 1:
            await asyncio.sleep(GAP_SECONDS)
    return True, int(sum(latencies) / len(latencies)), "", latencies


def _now_ms() -> int:
    return int(time.time() * 1000)


class RailynxScanner:
    """One background scan at a time; keeps progress and ranked results."""

    def __init__(self) -> None:
        self.state = self._blank()

    @staticmethod
    def _blank() -> dict[str, Any]:
        return {
            "running": False,
            "cancelled": False,
            "started_at": 0,
            "finished_at": 0,
            "cidr": "",
            "total": 0,
            "checked": 0,
            "alive": 0,
            "failed": 0,
            "concurrency": DEFAULT_CONCURRENCY,
            "parsed": None,
            "results": [],
            "recent": [],
            "last_error": "",
            "token": 0,
            "task": None,
        }

    def snapshot(self) -> dict[str, Any]:
        state = self.state
        parsed = state["parsed"] or {}
        return {
            "running": state["running"],
            "cancelled": state["cancelled"],
            "started_at": state["started_at"],
            "finished_at": state["finished_at"],
            "cidr": state["cidr"],
            "total": state["total"],
            "checked": state["checked"],
            "alive": state["alive"],
            "failed": state["failed"],
            "concurrency": state["concurrency"],
            "mode": parsed.get("mode", ""),
            "type": parsed.get("type", ""),
            "link_host": parsed.get("address", ""),
            "last_error": state["last_error"],
            "results": state["results"][:200],
            "recent": state["recent"][:24],
        }

    def cancel(self) -> dict[str, Any]:
        state = self.state
        if not state["running"]:
            return {"ok": False, "error": "اسکنی در حال اجرا نیست"}
        state["cancelled"] = True
        state["running"] = False
        state["finished_at"] = _now_ms()
        state["token"] += 1
        return {"ok": True}

    async def start(
        self,
        link: str,
        cidr: str | None = None,
        concurrency: int | None = None,
    ) -> dict[str, Any]:
        if self.state["running"]:
            raise RuntimeError("یک اسکن در حال اجرا است")
        parsed = parse_vless_link(link)
        range_text = str(cidr or DEFAULT_CIDR).strip()
        hosts = expand_cidr(range_text)
        try:
            workers = int(concurrency or DEFAULT_CONCURRENCY)
        except (TypeError, ValueError):
            workers = DEFAULT_CONCURRENCY
        workers = max(1, min(MAX_CONCURRENCY, workers))
        token = self.state["token"] + 1
        state = self._blank()
        state.update(
            running=True,
            started_at=_now_ms(),
            cidr=range_text,
            total=len(hosts),
            concurrency=workers,
            parsed=parsed,
            token=token,
        )
        self.state = state
        state["task"] = asyncio.create_task(self._run(state, parsed, hosts, workers))
        return self.snapshot()

    async def _run(
        self,
        state: dict[str, Any],
        parsed: dict[str, Any],
        hosts: list[str],
        workers: int,
    ) -> None:
        queue = list(hosts)
        next_index = 0
        results: list[dict[str, Any]] = []
        token = state["token"]

        def is_cancelled() -> bool:
            return state["cancelled"] or self.state is not state or state["token"] != token

        async def worker() -> None:
            nonlocal next_index
            while not is_cancelled():
                index = next_index
                next_index += 1
                if index >= len(queue):
                    return
                ip = queue[index]
                ok, latency, reason, samples = await _probe_thrice(parsed, ip, is_cancelled)
                if is_cancelled():
                    return
                state["checked"] += 1
                state["recent"].insert(
                    0,
                    {"ip": ip, "ok": ok, "latency": latency, "reason": reason, "at": _now_ms()},
                )
                del state["recent"][40:]
                if ok:
                    state["alive"] += 1
                    results.append({"ip": ip, "latency": latency, "samples": samples})
                    results.sort(key=lambda item: (item["latency"], item["ip"]))
                    state["results"] = list(results)
                else:
                    state["failed"] += 1

        try:
            await asyncio.gather(*[worker() for _ in range(workers)])
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # noqa: BLE001 - keep the failure visible to the UI
            if self.state is state:
                state["last_error"] = str(exc)
        finally:
            if self.state is state:
                state["running"] = False
                state["finished_at"] = _now_ms()
                state["task"] = None


scanner = RailynxScanner()


async def apply_clean_hosts(session, link: str, ips: list[str]) -> dict[str, Any]:
    """Replace the managed clean-IP hosts with the chosen IPs for this link's config."""
    from sqlalchemy import select

    from aral.core.autoboot import _inbound_path
    from aral.db import Host, Inbound

    parsed = parse_vless_link(link)
    cleaned: list[str] = []
    for raw in ips or []:
        try:
            ip = str(ipaddress.ip_address(str(raw).strip()))
        except ValueError:
            raise ValueError(f"آی‌پی نامعتبر: {raw}") from None
        if ip not in cleaned:
            cleaned.append(ip)
    if not cleaned:
        raise ValueError("حداقل یک آی‌پی انتخاب کنید")
    if len(cleaned) > MAX_APPLY_IPS:
        raise ValueError(f"حداکثر {MAX_APPLY_IPS} آی‌پی در هر بار")

    inbounds = list(
        (
            await session.execute(
                select(Inbound).where(Inbound.is_disabled.is_(False)).order_by(Inbound.id)
            )
        )
        .scalars()
        .unique()
        .all()
    )
    link_path = parsed["path"].split("?", 1)[0]
    inbound = next((item for item in inbounds if _inbound_path(item) == link_path), None)
    if inbound is None:
        inbound = next(
            (
                item
                for item in inbounds
                if item.protocol == "vless"
                and str(item.network or "").lower() == parsed["type"]
            ),
            None,
        )
    if inbound is None:
        raise ValueError("کانفیگ متناظر با این لینک در پنل پیدا نشد")

    old_hosts = list(
        (await session.execute(select(Host).where(Host.auto_key.like("clean:%"))))
        .scalars()
        .unique()
        .all()
    )
    for host in old_hosts:
        await session.delete(host)

    path = _inbound_path(inbound)
    for index, ip in enumerate(cleaned):
        session.add(
            Host(
                inbound_id=inbound.id,
                remark=f"🧹 IP تمیز {ip} · {inbound.remark or inbound.tag}"[:128],
                address=ip,
                port=443,
                sni=parsed["sni"] or None,
                host_header=parsed["host"] or parsed["sni"] or None,
                path=path,
                security="tls",
                alpn="http/1.1",
                fingerprint=parsed["fp"] or "chrome",
                location="clean",
                auto_key=f"clean:{inbound.id}:{ip}"[:64],
                priority=500 + index,
            )
        )
    await session.flush()
    return {"created": len(cleaned), "inbound_tag": inbound.tag, "ips": cleaned}


async def clear_clean_hosts(session) -> int:
    from sqlalchemy import select

    from aral.db import Host

    old_hosts = list(
        (await session.execute(select(Host).where(Host.auto_key.like("clean:%"))))
        .scalars()
        .unique()
        .all()
    )
    for host in old_hosts:
        await session.delete(host)
    await session.flush()
    return len(old_hosts)


async def clean_hosts_summary(session) -> dict[str, Any]:
    from sqlalchemy import select

    from aral.db import Host

    rows = list(
        (await session.execute(select(Host).where(Host.auto_key.like("clean:%")).order_by(Host.priority, Host.id)))
        .scalars()
        .unique()
        .all()
    )
    return {"count": len(rows), "ips": [host.address for host in rows]}


__all__ = [
    "DEFAULT_CIDR",
    "DEFAULT_CONCURRENCY",
    "MAX_HOSTS",
    "RailynxScanner",
    "apply_clean_hosts",
    "clean_hosts_summary",
    "clear_clean_hosts",
    "expand_cidr",
    "parse_vless_link",
    "scanner",
]
