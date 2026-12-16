from __future__ import annotations

import base64
from typing import Any

from aral.config import settings
from aral.core.links import Endpoint
from aral.db import Host, Inbound, User


def _stream(inbound: Inbound) -> dict[str, Any]:
    return inbound.stream_settings or {}


def _network(inbound: Inbound) -> str:
    stream = _stream(inbound)
    return str(stream.get("network") or inbound.network or "tcp").lower()


def _security(inbound: Inbound, host: Host | None) -> str:
    if host is not None and host.security:
        return host.security.lower()
    stream = _stream(inbound)
    return str(stream.get("security") or inbound.security or "none").lower()


def _transport_values(inbound: Inbound, host: Host | None) -> dict[str, str | None]:
    stream = _stream(inbound)
    network = _network(inbound)
    security = _security(inbound, host)
    sni = host.sni if host and host.sni else None
    host_header = host.host_header if host and host.host_header else None
    path = host.path if host and host.path else None
    service_name = None
    if network == "ws":
        ws = stream.get("wsSettings") or {}
        path = path or ws.get("path") or "/"
        host_header = host_header or (ws.get("headers") or {}).get("Host")
        if not sni:
            sni = host_header
    elif network == "grpc":
        service_name = path or (stream.get("grpcSettings") or {}).get("serviceName") or ""
        path = None
    elif network == "xhttp":
        xhttp = stream.get("xhttpSettings") or {}
        path = path or xhttp.get("path") or "/"
        host_header = host_header or xhttp.get("host")
    elif network == "httpupgrade":
        hu = stream.get("httpupgradeSettings") or {}
        path = path or hu.get("path") or "/"
        host_header = host_header or hu.get("host")
    elif network in {"h2", "http"}:
        h2 = stream.get("httpSettings") or {}
        path = path or h2.get("path") or "/"
        if not host_header:
            hosts = h2.get("host") or []
            host_header = hosts[0] if isinstance(hosts, list) and hosts else None
    tls_settings = stream.get("tlsSettings") or {}
    reality = stream.get("realitySettings") or {}
    if not sni:
        if security == "reality":
            sni = reality.get("serverName")
        else:
            sni = tls_settings.get("serverName")
    return {
        "sni": sni,
        "host": host_header,
        "path": path,
        "service_name": service_name,
        "alpn": host.alpn if host and host.alpn else None,
        "fingerprint": (host.fingerprint if host and host.fingerprint else None)
        or reality.get("fingerprint")
        or tls_settings.get("fingerprint"),
        "reality_public_key": reality.get("publicKey"),
        "reality_short_id": reality.get("shortId"),
    }


def _resolve_auto(value: str | None, default_address: str) -> str | None:
    """Replace the @auto placeholder with the currently learned server address."""
    if value is None or value == "":
        return None
    if value == "@auto":
        return default_address
    return value


def build_endpoints(user: User, inbounds: list[Inbound], server_address: str | None = None) -> list[Endpoint]:
    default_address = server_address or settings.default_server_address
    creds = user.credentials or {}
    endpoints: list[Endpoint] = []
    for inbound in inbounds:
        if inbound.is_disabled:
            continue
        active_hosts = [h for h in (inbound.hosts or []) if not h.is_disabled]
        node_address = inbound.node.address if inbound.node is not None else None
        base_address = node_address or default_address
        # When an inbound has no explicit hosts, one implicit host is built from
        # the inbound itself and the node (or default) address.
        rows: list[Host | None] = (
            sorted(active_hosts, key=lambda h: (h.priority, h.id)) if active_hosts else [None]
        )
        for host in rows:
            details = _transport_values(inbound, host)
            details["sni"] = _resolve_auto(details.get("sni"), default_address)
            details["host"] = _resolve_auto(details.get("host"), default_address)
            settings_blob = inbound.settings or {}
            method = str(settings_blob.get("method") or "aes-256-gcm").lower()
            flow = None
            flow_map = settings_blob.get("flow") if isinstance(settings_blob.get("flow"), dict) else None
            if flow_map and user.id is not None:
                flow = flow_map.get(str(user.id))
            if not flow:
                flow = settings_blob.get("user_flow") or None
            endpoints.append(
                Endpoint(
                    remark=(host.remark if host else None) or inbound.remark or inbound.tag,
                    address=_resolve_auto(host.address, default_address) if host else base_address,
                    
                    port=(host.port if host else None) or inbound.port,
                    protocol=inbound.protocol,
                    network=_network(inbound),
                    security=_security(inbound, host),
                    uuid=creds.get("uuid"),
                    password=creds.get("password") if inbound.protocol == "trojan" else creds.get("ss_password"),
                    method=method,
                    sni=details["sni"],
                    host=details["host"],
                    path=details["path"],
                    service_name=details["service_name"],
                    flow=flow,
                    alpn=details["alpn"],
                    fingerprint=details["fingerprint"],
                    reality_public_key=details["reality_public_key"],
                    reality_short_id=details["reality_short_id"],
                )
            )
    return endpoints


def encode_links(endpoints: list[Endpoint]) -> str:
    from aral.core.links import build_link

    links = [link for link in (build_link(ep) for ep in endpoints) if link]
    return base64.b64encode("\n".join(links).encode()).decode()
