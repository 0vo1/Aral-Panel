"""Public proxy ports and multi-location management.

Every default model (inbound) is published on all public ports, once with TLS
and once without TLS.  When multi-location mode is on, the same set of configs
is repeated for every enabled location (country).  A location can use the panel
domain or its own address / SNI (for example another server or CDN domain).
"""

from __future__ import annotations

import re
from typing import Any
from urllib.parse import urlsplit

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from aral.db import Host, Inbound, get_setting

# Public ports used by clients.  nginx listens on all of them (entrypoint.sh).
PUBLIC_PORTS: tuple[int, ...] = (443, 2053, 2058, 2083, 8443, 8080, 8000)
MAX_LOCATIONS = 50

DEFAULT_LOCATIONS: tuple[dict[str, Any], ...] = (
    {"code": "de", "name": "آلمان", "flag": "🇩🇪", "address": "", "sni": "", "enabled": True},
    {"code": "nl", "name": "هلند", "flag": "🇳🇱", "address": "", "sni": "", "enabled": True},
    {"code": "fi", "name": "فنلاند", "flag": "🇫🇮", "address": "", "sni": "", "enabled": True},
    {"code": "tr", "name": "ترکیه", "flag": "🇹🇷", "address": "", "sni": "", "enabled": True},
    {"code": "ae", "name": "امارات", "flag": "🇦🇪", "address": "", "sni": "", "enabled": True},
)

COUNTRY_CATALOG: tuple[dict[str, str], ...] = (
    {"code": "de", "name": "آلمان", "flag": "🇩🇪"},
    {"code": "nl", "name": "هلند", "flag": "🇳🇱"},
    {"code": "fi", "name": "فنلاند", "flag": "🇫🇮"},
    {"code": "fr", "name": "فرانسه", "flag": "🇫🇷"},
    {"code": "gb", "name": "انگلیس", "flag": "🇬🇧"},
    {"code": "us", "name": "آمریکا", "flag": "🇺🇸"},
    {"code": "tr", "name": "ترکیه", "flag": "🇹🇷"},
    {"code": "ae", "name": "امارات", "flag": "🇦🇪"},
    {"code": "se", "name": "سوئد", "flag": "🇸🇪"},
    {"code": "ch", "name": "سوئیس", "flag": "🇨🇭"},
    {"code": "at", "name": "اتریش", "flag": "🇦🇹"},
    {"code": "pl", "name": "لهستان", "flag": "🇵🇱"},
    {"code": "ro", "name": "رومانی", "flag": "🇷🇴"},
    {"code": "ir", "name": "ایران", "flag": "🇮🇷"},
    {"code": "ru", "name": "روسیه", "flag": "🇷🇺"},
    {"code": "sg", "name": "سنگاپور", "flag": "🇸🇬"},
    {"code": "jp", "name": "ژاپن", "flag": "🇯🇵"},
    {"code": "ca", "name": "کانادا", "flag": "🇨🇦"},
    {"code": "es", "name": "اسپانیا", "flag": "🇪🇸"},
    {"code": "it", "name": "ایتالیا", "flag": "🇮🇹"},
    {"code": "cz", "name": "چک", "flag": "🇨🇿"},
    {"code": "lt", "name": "لیتوانی", "flag": "🇱🇹"},
    {"code": "lv", "name": "لتونی", "flag": "🇱🇻"},
    {"code": "hk", "name": "هنگ‌کنگ", "flag": "🇭🇰"},
    {"code": "kr", "name": "کره جنوبی", "flag": "🇰🇷"},
    {"code": "in", "name": "هند", "flag": "🇮🇳"},
    {"code": "au", "name": "استرالیا", "flag": "🇦🇺"},
    {"code": "br", "name": "برزیل", "flag": "🇧🇷"},
    {"code": "no", "name": "نروژ", "flag": "🇳🇴"},
    {"code": "dk", "name": "دانمارک", "flag": "🇩🇰"},
)

_CODE_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{1,15}$")
_ADDR_RE = re.compile(r"^(?=.{4,253}$)[a-z0-9]([a-z0-9.-]*[a-z0-9])?$", re.IGNORECASE)


def _clean_address(raw: Any) -> str:
    value = str(raw or "").strip()
    if not value:
        return ""
    if "://" in value:
        value = urlsplit(value).hostname or ""
    value = value.strip().lower().rstrip(".")
    if not _ADDR_RE.match(value):
        return ""
    if any(ch in value for ch in " /\\"):
        return ""
    return value


def normalize_locations(raw: Any) -> list[dict[str, Any]]:
    """Validate and de-duplicate a location list from settings or the API."""
    if not isinstance(raw, list):
        return []
    result: list[dict[str, Any]] = []
    seen: set[str] = set()
    for item in raw:
        if not isinstance(item, dict):
            continue
        code = str(item.get("code") or "").strip().lower()
        if not _CODE_RE.match(code) or code in seen:
            continue
        seen.add(code)
        name = str(item.get("name") or "").strip()[:40] or code
        flag = str(item.get("flag") or "").strip()[:8]
        result.append(
            {
                "code": code,
                "name": name,
                "flag": flag,
                "address": _clean_address(item.get("address")),
                "sni": _clean_address(item.get("sni")),
                "enabled": bool(item.get("enabled", True)),
            }
        )
        if len(result) >= MAX_LOCATIONS:
            break
    return result


async def load_locations_config(session: AsyncSession) -> tuple[bool, list[dict[str, Any]]]:
    """Return (multi_location, locations), falling back to the defaults."""
    raw_locations = await get_setting(session, "locations", None)
    if raw_locations is None:
        locations = [dict(loc) for loc in DEFAULT_LOCATIONS]
    else:
        locations = normalize_locations(raw_locations)
    multi = await get_setting(session, "multi_location", None)
    if multi is None:
        multi = True
    return bool(multi), locations


async def sync_location_hosts(session: AsyncSession) -> dict[str, int]:
    """Create / update / remove the managed hosts for ports and locations.

    Managed hosts are identified by ``auto_key``:
      base:<port>:<tls|none>       base configs (443 TLS reuses the old host)
      loc:<code>:<port>:<tls|none> one full set per enabled location
    Existing user-made hosts are never touched.
    """
    from aral.core.autoboot import AUTO_ADDRESS, DEFAULT_INBOUNDS, _inbound_path

    inbounds = {
        inbound.tag: inbound
        for inbound in (await session.execute(select(Inbound))).scalars().unique().all()
    }
    specs = [
        (spec, inbounds[str(spec["tag"])])
        for spec in DEFAULT_INBOUNDS
        if str(spec["tag"]) in inbounds
    ]
    multi, locations = await load_locations_config(session)
    active_locations = [loc for loc in locations if loc.get("enabled", True)] if multi else []

    hosts = list((await session.execute(select(Host).order_by(Host.id))).scalars().unique().all())
    by_key: dict[str, Host] = {h.auto_key: h for h in hosts if h.auto_key}

    desired: dict[str, dict[str, Any]] = {}
    for spec, inbound in specs:
        path = _inbound_path(inbound)
        spec_remark = str(spec["remark"])
        tag = str(spec["tag"])
        for port_index, port in enumerate(PUBLIC_PORTS):
            for security in ("tls", "none"):
                tls = security == "tls"
                label = f"{port} {'TLS' if tls else 'NoTLS'}"
                desired[f"base:{tag}:{port}:{security}"] = {
                    "inbound_id": inbound.id,
                    "remark": f"{spec_remark} · {label}",
                    "address": AUTO_ADDRESS,
                    "port": port,
                    "sni": AUTO_ADDRESS,
                    "host_header": AUTO_ADDRESS,
                    "path": path,
                    "security": security,
                    "alpn": "http/1.1" if tls else None,
                    "fingerprint": str(spec["fingerprint"]) if tls else None,
                    "priority": port_index * 2 + (0 if tls else 1),
                    "location": None,
                    "adopt_existing": port == 443 and tls,
                }
        for loc_index, loc in enumerate(active_locations):
            code = str(loc["code"])
            title = f"{loc.get('flag') or ''} {loc['name']}".strip()
            address = loc.get("address") or AUTO_ADDRESS
            sni = loc.get("sni") or loc.get("address") or AUTO_ADDRESS
            for port_index, port in enumerate(PUBLIC_PORTS):
                for security in ("tls", "none"):
                    tls = security == "tls"
                    desired[f"loc:{code}:{tag}:{port}:{security}"] = {
                        "inbound_id": inbound.id,
                        "remark": f"{title} | {spec_remark} · {port} {'TLS' if tls else 'NoTLS'}",
                        "address": address,
                        "port": port,
                        "sni": sni,
                        "host_header": sni,
                        "path": path,
                        "security": security,
                        "alpn": "http/1.1" if tls else None,
                        "fingerprint": str(spec["fingerprint"]) if tls else None,
                        "priority": 1000 + loc_index * 100 + port_index * 2 + (0 if tls else 1),
                        "location": code,
                        "adopt_existing": False,
                    }

    created = updated = deleted = 0
    _HOST_FIELDS = (
        "address",
        "port",
        "sni",
        "host_header",
        "path",
        "security",
        "alpn",
        "fingerprint",
        "priority",
    )

    for key, fields in desired.items():
        host = by_key.get(key)
        if host is None and fields["adopt_existing"] and fields["location"] is None:
            # Upgrade: the original 443/TLS host created by older versions is reused.
            candidate = next(
                (
                    h
                    for h in hosts
                    if not h.auto_key
                    and h.inbound_id == fields["inbound_id"]
                    and (h.port == 443)
                    and str(h.security or "").lower() == "tls"
                ),
                None,
            )
            if candidate is not None:
                candidate.auto_key = key
                by_key[key] = candidate
                host = candidate
                updated += 1
        if host is None:
            session.add(
                Host(
                    inbound_id=fields["inbound_id"],
                    remark=fields["remark"],
                    address=fields["address"],
                    port=fields["port"],
                    sni=fields["sni"],
                    host_header=fields["host_header"],
                    path=fields["path"],
                    security=fields["security"],
                    alpn=fields["alpn"],
                    fingerprint=fields["fingerprint"],
                    priority=fields["priority"],
                    location=fields["location"],
                    auto_key=key,
                )
            )
            created += 1
            continue
        if fields["adopt_existing"] and fields["location"] is None:
            # Leave the original host's user-visible fields alone; it already works.
            continue
        changed = False
        if host.remark != fields["remark"]:
            host.remark = fields["remark"]
            changed = True
        if host.location != fields["location"]:
            host.location = fields["location"]
            changed = True
        for name in _HOST_FIELDS:
            if getattr(host, name) != fields[name]:
                setattr(host, name, fields[name])
                changed = True
        if changed:
            updated += 1

    for host in hosts:
        if host.auto_key and host.auto_key not in desired:
            await session.delete(host)
            deleted += 1

    await session.flush()
    return {
        "created": created,
        "updated": updated,
        "deleted": deleted,
        "base_hosts": sum(1 for key in desired if key.startswith("base:")),
        "location_hosts": sum(1 for key in desired if key.startswith("loc:")),
        "locations": len(active_locations),
    }


async def locations_state(session: AsyncSession) -> dict[str, Any]:
    """Data for GET/PUT /api/locations and the panel UI."""
    from aral.core.autoboot import DEFAULT_INBOUNDS

    multi, locations = await load_locations_config(session)
    enabled = [loc for loc in locations if loc.get("enabled", True)] if multi else []
    per_location = len(DEFAULT_INBOUNDS) * len(PUBLIC_PORTS) * 2
    stored = int(
        (await session.execute(select(func.count(Host.id)).where(Host.auto_key.like("loc:%")))).scalar_one()
        or 0
    )
    return {
        "multi_location": multi,
        "locations": locations,
        "ports": list(PUBLIC_PORTS),
        "per_location": per_location,
        "base_configs": per_location,
        "total_configs": per_location + per_location * len(enabled),
        "stored_location_hosts": stored,
        "catalog": [dict(c) for c in COUNTRY_CATALOG],
    }


__all__ = [
    "COUNTRY_CATALOG",
    "DEFAULT_LOCATIONS",
    "MAX_LOCATIONS",
    "PUBLIC_PORTS",
    "load_locations_config",
    "locations_state",
    "normalize_locations",
    "sync_location_hosts",
]
