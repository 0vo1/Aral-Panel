"""Locations and 443-only host management.

Only port 443 with TLS works through the Railway HTTPS edge, so every default
model (inbound) gets one base host on 443/TLS.  When multi-location mode is on,
the same set is repeated for every enabled location (country).  A location can
use the panel domain or its own address / SNI.  Clean-IP hosts created by the
scanner (auto_key starting with ``clean:``) are left alone here.
"""

from __future__ import annotations

import re
from typing import Any
from urllib.parse import urlsplit

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from aral.db import Host, Inbound, get_setting, set_setting

# The only public port that passes Railway's HTTPS edge.
PUBLIC_PORTS: tuple[int, ...] = (443,)
MAX_LOCATIONS = 128

# Countries enabled by default (50); every one gets the full 12-config set.
DEFAULT_COUNTRY_CODES: tuple[str, ...] = (
    "us", "ca", "gb", "fr", "de", "nl", "se", "ch", "fi", "pl",
    "ua", "br", "it", "au", "mx", "hu",
    "no", "dk", "at", "es", "pt", "ie", "be", "lu", "cz", "sk", "ro", "bg",
    "gr", "hr", "rs", "lt", "lv", "ee",
    "tr", "il", "ae", "sa",
    "jp", "kr", "sg", "hk", "in", "id", "my", "th", "vn",
    "nz", "za", "ar",
)

# Default sets shipped by older versions; replaced automatically on upgrade.
LEGACY_DEFAULT_CODES = frozenset({"de", "nl", "fi", "tr", "ae"})
LEGACY_DEFAULT_SETS: tuple[frozenset[str], ...] = (
    LEGACY_DEFAULT_CODES,
    frozenset({"us", "ca", "gb", "fr", "de", "nl", "se", "ch", "fi", "pl"}),
)

COUNTRY_CATALOG: tuple[dict[str, str], ...] = (
    {"code": "us", "name": "آمریکا", "flag": "🇺🇸"},
    {"code": "ca", "name": "کانادا", "flag": "🇨🇦"},
    {"code": "gb", "name": "انگلیس", "flag": "🇬🇧"},
    {"code": "fr", "name": "فرانسه", "flag": "🇫🇷"},
    {"code": "de", "name": "آلمان", "flag": "🇩🇪"},
    {"code": "nl", "name": "هلند", "flag": "🇳🇱"},
    {"code": "se", "name": "سوئد", "flag": "🇸🇪"},
    {"code": "ch", "name": "سوئیس", "flag": "🇨🇭"},
    {"code": "fi", "name": "فنلاند", "flag": "🇫🇮"},
    {"code": "pl", "name": "لهستان", "flag": "🇵🇱"},
    {"code": "ua", "name": "اوکراین", "flag": "🇺🇦"},
    {"code": "br", "name": "برزیل", "flag": "🇧🇷"},
    {"code": "it", "name": "ایتالیا", "flag": "🇮🇹"},
    {"code": "au", "name": "استرالیا", "flag": "🇦🇺"},
    {"code": "mx", "name": "مکزیک", "flag": "🇲🇽"},
    {"code": "hu", "name": "مجارستان", "flag": "🇭🇺"},
    {"code": "no", "name": "نروژ", "flag": "🇳🇴"},
    {"code": "dk", "name": "دانمارک", "flag": "🇩🇰"},
    {"code": "at", "name": "اتریش", "flag": "🇦🇹"},
    {"code": "es", "name": "اسپانیا", "flag": "🇪🇸"},
    {"code": "pt", "name": "پرتغال", "flag": "🇵🇹"},
    {"code": "ie", "name": "ایرلند", "flag": "🇮🇪"},
    {"code": "be", "name": "بلژیک", "flag": "🇧🇪"},
    {"code": "lu", "name": "لوکزامبورگ", "flag": "🇱🇺"},
    {"code": "cz", "name": "چک", "flag": "🇨🇿"},
    {"code": "sk", "name": "اسلواکی", "flag": "🇸🇰"},
    {"code": "ro", "name": "رومانی", "flag": "🇷🇴"},
    {"code": "bg", "name": "بلغارستان", "flag": "🇧🇬"},
    {"code": "gr", "name": "یونان", "flag": "🇬🇷"},
    {"code": "hr", "name": "کرواسی", "flag": "🇭🇷"},
    {"code": "si", "name": "اسلوونی", "flag": "🇸🇮"},
    {"code": "rs", "name": "صربستان", "flag": "🇷🇸"},
    {"code": "lt", "name": "لیتوانی", "flag": "🇱🇹"},
    {"code": "lv", "name": "لتونی", "flag": "🇱🇻"},
    {"code": "ee", "name": "استونی", "flag": "🇪🇪"},
    {"code": "md", "name": "مولداوی", "flag": "🇲🇩"},
    {"code": "al", "name": "آلبانی", "flag": "🇦🇱"},
    {"code": "mk", "name": "مقدونیه شمالی", "flag": "🇲🇰"},
    {"code": "ba", "name": "بوسنی", "flag": "🇧🇦"},
    {"code": "me", "name": "مونته‌نگرو", "flag": "🇲🇪"},
    {"code": "is", "name": "ایسلند", "flag": "🇮🇸"},
    {"code": "mt", "name": "مالت", "flag": "🇲🇹"},
    {"code": "cy", "name": "قبرس", "flag": "🇨🇾"},
    {"code": "tr", "name": "ترکیه", "flag": "🇹🇷"},
    {"code": "il", "name": "اسرائیل", "flag": "🇮🇱"},
    {"code": "ae", "name": "امارات", "flag": "🇦🇪"},
    {"code": "sa", "name": "عربستان", "flag": "🇸🇦"},
    {"code": "qa", "name": "قطر", "flag": "🇶🇦"},
    {"code": "kw", "name": "کویت", "flag": "🇰🇼"},
    {"code": "bh", "name": "بحرین", "flag": "🇧🇭"},
    {"code": "om", "name": "عمان", "flag": "🇴🇲"},
    {"code": "jo", "name": "اردن", "flag": "🇯🇴"},
    {"code": "lb", "name": "لبنان", "flag": "🇱🇧"},
    {"code": "iq", "name": "عراق", "flag": "🇮🇶"},
    {"code": "ir", "name": "ایران", "flag": "🇮🇷"},
    {"code": "ru", "name": "روسیه", "flag": "🇷🇺"},
    {"code": "by", "name": "بلاروس", "flag": "🇧🇾"},
    {"code": "kz", "name": "قزاقستان", "flag": "🇰🇿"},
    {"code": "uz", "name": "ازبکستان", "flag": "🇺🇿"},
    {"code": "ge", "name": "گرجستان", "flag": "🇬🇪"},
    {"code": "am", "name": "ارمنستان", "flag": "🇦🇲"},
    {"code": "az", "name": "آذربایجان", "flag": "🇦🇿"},
    {"code": "in", "name": "هند", "flag": "🇮🇳"},
    {"code": "pk", "name": "پاکستان", "flag": "🇵🇰"},
    {"code": "sg", "name": "سنگاپور", "flag": "🇸🇬"},
    {"code": "jp", "name": "ژاپن", "flag": "🇯🇵"},
    {"code": "kr", "name": "کره جنوبی", "flag": "🇰🇷"},
    {"code": "hk", "name": "هنگ‌کنگ", "flag": "🇭🇰"},
    {"code": "tw", "name": "تایوان", "flag": "🇹🇼"},
    {"code": "cn", "name": "چین", "flag": "🇨🇳"},
    {"code": "my", "name": "مالزی", "flag": "🇲🇾"},
    {"code": "th", "name": "تایلند", "flag": "🇹🇭"},
    {"code": "vn", "name": "ویتنام", "flag": "🇻🇳"},
    {"code": "id", "name": "اندونزی", "flag": "🇮🇩"},
    {"code": "ph", "name": "فیلیپین", "flag": "🇵🇭"},
    {"code": "nz", "name": "نیوزیلند", "flag": "🇳🇿"},
    {"code": "za", "name": "آفریقای جنوبی", "flag": "🇿🇦"},
    {"code": "ng", "name": "نیجریه", "flag": "🇳🇬"},
    {"code": "ke", "name": "کنیا", "flag": "🇰🇪"},
    {"code": "eg", "name": "مصر", "flag": "🇪🇬"},
    {"code": "ma", "name": "مراکش", "flag": "🇲🇦"},
    {"code": "tn", "name": "تونس", "flag": "🇹🇳"},
    {"code": "ar", "name": "آرژانتین", "flag": "🇦🇷"},
    {"code": "cl", "name": "شیلی", "flag": "🇨🇱"},
    {"code": "co", "name": "کلمبیا", "flag": "🇨🇴"},
    {"code": "pe", "name": "پرو", "flag": "🇵🇪"},
)

_CATALOG_BY_CODE: dict[str, dict[str, str]] = {item["code"]: item for item in COUNTRY_CATALOG}

DEFAULT_LOCATIONS: tuple[dict[str, Any], ...] = tuple(
    {
        "code": code,
        "name": _CATALOG_BY_CODE[code]["name"],
        "flag": _CATALOG_BY_CODE[code]["flag"],
        "address": "",
        "sni": "",
        "enabled": True,
    }
    for code in DEFAULT_COUNTRY_CODES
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


def is_legacy_default_locations(locations: list[dict[str, Any]]) -> bool:
    """True when the list is exactly one of the old untouched default sets."""
    if not locations:
        return False
    codes = {loc["code"] for loc in locations}
    if codes not in LEGACY_DEFAULT_SETS:
        return False
    return all(not loc.get("address") and not loc.get("sni") for loc in locations)


def default_locations() -> list[dict[str, Any]]:
    return [dict(loc) for loc in DEFAULT_LOCATIONS]


async def load_locations_config(session: AsyncSession) -> tuple[bool, list[dict[str, Any]]]:
    """Return (multi_location, locations), falling back to the defaults."""
    raw_locations = await get_setting(session, "locations", None)
    if raw_locations is None:
        locations = default_locations()
    else:
        locations = normalize_locations(raw_locations)
        if is_legacy_default_locations(locations):
            locations = default_locations()
    multi = await get_setting(session, "multi_location", None)
    if multi is None:
        multi = True
    return bool(multi), locations


async def sync_location_hosts(session: AsyncSession) -> dict[str, int]:
    """Create / update / remove the managed 443 hosts for the base set and locations.

    Managed hosts are identified by ``auto_key``:
      base:<tag>:443:tls          base configs (the original host is reused)
      loc:<code>:<tag>:443:tls    one full set per enabled location
    Existing user-made hosts and clean-IP hosts (``clean:...``) are never touched.
    """
    from aral.core.autoboot import AUTO_ADDRESS, DEFAULT_INBOUNDS, _inbound_path

    # Upgrade path: the old default locations are replaced by the new countries.
    raw_locations = await get_setting(session, "locations", None)
    if raw_locations is not None and is_legacy_default_locations(normalize_locations(raw_locations)):
        await set_setting(session, "locations", default_locations())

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
    for index, (spec, inbound) in enumerate(specs):
        tag = str(spec["tag"])
        desired[f"base:{tag}:443:tls"] = {
            "inbound_id": inbound.id,
            "remark": str(spec["remark"]),
            "address": AUTO_ADDRESS,
            "port": 443,
            "sni": AUTO_ADDRESS,
            "host_header": AUTO_ADDRESS,
            "path": _inbound_path(inbound),
            "security": "tls",
            "alpn": "http/1.1",
            "fingerprint": str(spec["fingerprint"]),
            "priority": index,
            "location": None,
            "adopt_existing": True,
        }
    for loc_index, loc in enumerate(active_locations):
        code = str(loc["code"])
        title = f"{loc.get('flag') or ''} {loc['name']}".strip()
        address = loc.get("address") or AUTO_ADDRESS
        sni = loc.get("sni") or loc.get("address") or AUTO_ADDRESS
        for index, (spec, inbound) in enumerate(specs):
            tag = str(spec["tag"])
            desired[f"loc:{code}:{tag}:443:tls"] = {
                "inbound_id": inbound.id,
                "remark": f"{title} | {spec['remark']}",
                "address": address,
                "port": 443,
                "sni": sni,
                "host_header": sni,
                "path": _inbound_path(inbound),
                "security": "tls",
                "alpn": "http/1.1",
                "fingerprint": str(spec["fingerprint"]),
                "priority": 1000 + loc_index * 100 + index,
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
        if not host.auto_key or host.auto_key.startswith("clean:"):
            continue
        if host.auto_key not in desired:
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
    per_location = len(DEFAULT_INBOUNDS)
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
    "LEGACY_DEFAULT_CODES",
    "MAX_LOCATIONS",
    "PUBLIC_PORTS",
    "default_locations",
    "is_legacy_default_locations",
    "load_locations_config",
    "locations_state",
    "normalize_locations",
    "sync_location_hosts",
]
