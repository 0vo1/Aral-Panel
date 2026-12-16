from __future__ import annotations

import base64
import json
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import quote, urlencode


@dataclass
class Endpoint:
    """A resolved connection endpoint for one subscription entry."""

    remark: str
    address: str
    port: int
    protocol: str
    network: str
    security: str
    uuid: str | None = None
    password: str | None = None
    method: str | None = None  # shadowsocks cipher
    sni: str | None = None
    host: str | None = None
    path: str | None = None
    service_name: str | None = None
    flow: str | None = None
    alpn: str | None = None
    fingerprint: str | None = None
    reality_public_key: str | None = None
    reality_short_id: str | None = None
    flow_extra: dict[str, Any] = field(default_factory=dict)


def _b64(value: str) -> str:
    return base64.urlsafe_b64encode(value.encode()).decode().rstrip("=")


def _q(value: str | None) -> str:
    return quote(value or "", safe="")


def build_link(ep: Endpoint) -> str | None:
    if ep.protocol == "vless":
        params: dict[str, str] = {"type": ep.network, "security": ep.security, "encryption": "none"}
        if ep.flow:
            params["flow"] = ep.flow
        if ep.security in {"tls", "reality"}:
            if ep.sni:
                params["sni"] = ep.sni
            if ep.fingerprint:
                params["fp"] = ep.fingerprint
            if ep.alpn:
                params["alpn"] = ep.alpn
        if ep.security == "reality":
            if ep.reality_public_key:
                params["pbk"] = ep.reality_public_key
            if ep.reality_short_id:
                params["sid"] = ep.reality_short_id
        params.update(_transport_link_params(ep))
        fragment = _q(ep.remark)
        return f"vless://{ep.uuid}@{ep.address}:{ep.port}?{urlencode(params, quote_via=quote)}#{fragment}"

    if ep.protocol == "vmess":
        payload: dict[str, Any] = {
            "v": "2",
            "ps": ep.remark,
            "add": ep.address,
            "port": str(ep.port),
            "id": ep.uuid,
            "aid": "0",
            "scy": "auto",
            "net": ep.network,
            "type": "none",
            "host": ep.host or "",
            "path": ep.path or ep.service_name or "",
            "tls": "tls" if ep.security in {"tls", "reality"} else "",
            "sni": ep.sni or ep.host or "",
            "alpn": ep.alpn or "",
            "fp": ep.fingerprint or "",
        }
        return "vmess://" + base64.b64encode(json.dumps(payload, ensure_ascii=False).encode()).decode()

    if ep.protocol == "trojan":
        params = {"type": ep.network, "security": ep.security if ep.security != "none" else "tls"}
        if ep.sni:
            params["sni"] = ep.sni
        if ep.fingerprint:
            params["fp"] = ep.fingerprint
        if ep.alpn:
            params["alpn"] = ep.alpn
        if ep.security == "reality":
            if ep.reality_public_key:
                params["pbk"] = ep.reality_public_key
            if ep.reality_short_id:
                params["sid"] = ep.reality_short_id
        params.update(_transport_link_params(ep))
        return f"trojan://{_q(ep.password)}@{ep.address}:{ep.port}?{urlencode(params, quote_via=quote)}#{_q(ep.remark)}"

    if ep.protocol == "shadowsocks":
        userinfo = _b64(f"{ep.method or 'aes-256-gcm'}:{ep.password}")
        return f"ss://{userinfo}@{ep.address}:{ep.port}#{_q(ep.remark)}"

    return None


def _transport_link_params(ep: Endpoint) -> dict[str, str]:
    params: dict[str, str] = {}
    if ep.network == "ws":
        params["path"] = ep.path or "/"
        if ep.host:
            params["host"] = ep.host
    elif ep.network == "grpc":
        params["serviceName"] = ep.service_name or (ep.path or "")
        if ep.host:
            params["mode"] = "multi"
    elif ep.network == "xhttp":
        params["path"] = ep.path or "/"
        if ep.host:
            params["host"] = ep.host
        params["mode"] = "auto"
    elif ep.network == "httpupgrade":
        params["path"] = ep.path or "/"
        if ep.host:
            params["host"] = ep.host
    elif ep.network in {"tcp", "raw", "h2", "http"}:
        if ep.network in {"h2", "http"}:
            params["type"] = "http"
            params["path"] = ep.path or "/"
            if ep.host:
                params["host"] = ep.host
    return params


def build_clash_proxy(ep: Endpoint) -> dict[str, Any]:
    tls = ep.security in {"tls", "reality"}
    proxy: dict[str, Any] = {"name": ep.remark, "server": ep.address, "port": ep.port, "udp": True}
    if ep.protocol == "vless":
        proxy.update({"type": "vless", "uuid": ep.uuid, "tls": tls})
        if tls:
            proxy["servername"] = ep.sni or ep.host or ep.address
            if ep.fingerprint:
                proxy["client-fingerprint"] = ep.fingerprint
        if ep.flow:
            proxy["flow"] = ep.flow
        if ep.security == "reality":
            proxy["reality-opts"] = {
                "public-key": ep.reality_public_key or "",
                "short-id": ep.reality_short_id or "",
            }
    elif ep.protocol == "vmess":
        proxy.update({"type": "vmess", "uuid": ep.uuid, "alterId": 0, "cipher": "auto", "tls": tls})
        if tls:
            proxy["servername"] = ep.sni or ep.host or ep.address
        if ep.fingerprint:
            proxy["client-fingerprint"] = ep.fingerprint
    elif ep.protocol == "trojan":
        proxy.update({"type": "trojan", "password": ep.password, "sni": ep.sni or ep.host or ep.address})
        if ep.fingerprint:
            proxy["client-fingerprint"] = ep.fingerprint
        if ep.alpn:
            proxy["alpn"] = _split_alpn(ep.alpn)
    elif ep.protocol == "shadowsocks":
        proxy.update({"type": "ss", "cipher": ep.method or "aes-256-gcm", "password": ep.password})
    else:
        return {}

    if ep.network == "ws":
        ws_opts: dict[str, Any] = {"path": ep.path or "/"}
        if ep.host:
            ws_opts["headers"] = {"Host": ep.host}
        proxy["network"] = "ws"
        proxy["ws-opts"] = ws_opts
    elif ep.network == "grpc":
        proxy["network"] = "grpc"
        proxy["grpc-opts"] = {"grpc-service-name": ep.service_name or (ep.path or "")}
    elif ep.network == "xhttp":
        proxy["network"] = "xhttp"
        xhttp_opts: dict[str, Any] = {"path": ep.path or "/"}
        if ep.host:
            xhttp_opts["headers"] = {"Host": ep.host}
        proxy["xhttp-opts"] = xhttp_opts
    elif ep.network == "httpupgrade":
        proxy["network"] = "ws"
        upgrade_opts: dict[str, Any] = {"path": ep.path or "/", "v2ray-http-upgrade": True}
        if ep.host:
            upgrade_opts["headers"] = {"Host": ep.host}
        proxy["ws-opts"] = upgrade_opts
    elif ep.network in {"h2", "http"}:
        proxy["network"] = "h2"
        h2_opts: dict[str, Any] = {"path": ep.path or "/"}
        if ep.host:
            h2_opts["host"] = [ep.host]
        proxy["h2-opts"] = h2_opts
    else:
        proxy["network"] = "tcp"
    return proxy


def _split_alpn(value: str) -> list[str]:
    return [part.strip() for part in value.split(",") if part.strip()]


def render_clash(endpoints: list[Endpoint]) -> str:
    proxies = [p for p in (build_clash_proxy(ep) for ep in endpoints) if p]
    names = [p["name"] for p in proxies]
    lines: list[str] = ["mixed-port: 7890", "allow-lan: false", "mode: rule", "log-level: info", "proxies:"]
    for proxy in proxies:
        lines.append(f"  - {json.dumps(proxy, ensure_ascii=False)}")
    lines.append("proxy-groups:")
    lines.append(f"  - name: ARAL")
    lines.append("    type: select")
    lines.append("    proxies:")
    for name in names + ["DIRECT"]:
        lines.append(f"      - {json.dumps(name, ensure_ascii=False)}")
    lines.append("rules:")
    lines.append("  - MATCH,ARAL")
    return "\n".join(lines) + "\n"


def build_singbox_outbound(ep: Endpoint, tag: str) -> dict[str, Any]:
    outbound: dict[str, Any] = {
        "tag": tag,
        "server": ep.address,
        "server_port": ep.port,
    }
    tls = ep.security in {"tls", "reality"}
    if ep.protocol == "vless":
        outbound.update({"type": "vless", "uuid": ep.uuid})
        if ep.flow:
            outbound["flow"] = ep.flow
    elif ep.protocol == "vmess":
        outbound.update({"type": "vmess", "uuid": ep.uuid, "security": "auto", "alter_id": 0})
    elif ep.protocol == "trojan":
        outbound.update({"type": "trojan", "password": ep.password})
    elif ep.protocol == "shadowsocks":
        outbound.update({"type": "shadowsocks", "method": ep.method or "aes-256-gcm", "password": ep.password})
    if tls:
        tls_block: dict[str, Any] = {"enabled": True, "server_name": ep.sni or ep.host or ep.address}
        if ep.fingerprint:
            tls_block["utls"] = {"enabled": True, "fingerprint": ep.fingerprint}
        if ep.alpn:
            tls_block["alpn"] = _split_alpn(ep.alpn)
        if ep.security == "reality":
            tls_block["reality"] = {
                "enabled": True,
                "public_key": ep.reality_public_key or "",
                "short_id": ep.reality_short_id or "",
            }
        outbound["tls"] = tls_block
    if ep.network == "ws":
        transport: dict[str, Any] = {"type": "ws", "path": ep.path or "/"}
        if ep.host:
            transport["headers"] = {"Host": ep.host}
        outbound["transport"] = transport
    elif ep.network == "grpc":
        outbound["transport"] = {"type": "grpc", "service_name": ep.service_name or (ep.path or "")}
    elif ep.network == "xhttp":
        transport = {"type": "xhttp", "path": ep.path or "/"}
        if ep.host:
            transport["host"] = ep.host
        outbound["transport"] = transport
    elif ep.network == "httpupgrade":
        transport = {"type": "httpupgrade", "path": ep.path or "/"}
        if ep.host:
            transport["host"] = ep.host
        outbound["transport"] = transport
    elif ep.network in {"h2", "http"}:
        transport = {"type": "http", "path": ep.path or "/"}
        if ep.host:
            transport["host"] = [ep.host]
        outbound["transport"] = transport
    return outbound


def render_singbox(endpoints: list[Endpoint]) -> str:
    outbounds: list[dict[str, Any]] = []
    tags: list[str] = []
    for idx, ep in enumerate(endpoints):
        tag = f"{ep.remark} [{idx + 1}]"
        outbounds.append(build_singbox_outbound(ep, tag))
        tags.append(tag)
    outbounds.append({"type": "selector", "tag": "ARAL", "outbounds": tags + ["direct"], "default": tags[0] if tags else "direct"})
    outbounds.append({"type": "direct", "tag": "direct"})
    config = {
        "outbounds": outbounds,
        "route": {"final": "ARAL"},
    }
    return json.dumps(config, ensure_ascii=False, indent=2)


def build_xray_outbound(ep: Endpoint, tag: str) -> dict[str, Any]:
    user: dict[str, Any] = {}
    if ep.protocol == "vless":
        user = {"id": ep.uuid, "encryption": "none"}
        if ep.flow:
            user["flow"] = ep.flow
    elif ep.protocol == "vmess":
        user = {"id": ep.uuid, "alterId": 0, "security": "auto"}
    elif ep.protocol == "trojan":
        user = {"password": ep.password}
    elif ep.protocol == "shadowsocks":
        user = {"method": ep.method or "aes-256-gcm", "password": ep.password}

    stream: dict[str, Any] = {"network": ep.network if ep.network != "raw" else "tcp"}
    if ep.security in {"tls", "reality"}:
        stream["security"] = ep.security
        if ep.security == "tls":
            tls_settings: dict[str, Any] = {"serverName": ep.sni or ep.host or ep.address}
            if ep.fingerprint:
                tls_settings["fingerprint"] = ep.fingerprint
            if ep.alpn:
                tls_settings["alpn"] = _split_alpn(ep.alpn)
            stream["tlsSettings"] = tls_settings
        else:
            stream["realitySettings"] = {
                "serverName": ep.sni or ep.host or ep.address,
                "publicKey": ep.reality_public_key or "",
                "shortId": ep.reality_short_id or "",
                "fingerprint": ep.fingerprint or "chrome",
            }
    else:
        stream["security"] = "none"
    if ep.network == "ws":
        ws_settings: dict[str, Any] = {"path": ep.path or "/"}
        if ep.host:
            ws_settings["headers"] = {"Host": ep.host}
        stream["wsSettings"] = ws_settings
    elif ep.network == "grpc":
        stream["grpcSettings"] = {"serviceName": ep.service_name or (ep.path or "")}
    elif ep.network == "xhttp":
        xhttp_settings: dict[str, Any] = {"path": ep.path or "/", "mode": "auto"}
        if ep.host:
            xhttp_settings["host"] = ep.host
        stream["xhttpSettings"] = xhttp_settings
    elif ep.network == "httpupgrade":
        upgrade_settings: dict[str, Any] = {"path": ep.path or "/"}
        if ep.host:
            upgrade_settings["host"] = ep.host
        stream["httpupgradeSettings"] = upgrade_settings
    elif ep.network in {"h2", "http"}:
        stream["network"] = "h2"
        h2_settings: dict[str, Any] = {"path": ep.path or "/"}
        if ep.host:
            h2_settings["host"] = [ep.host]
        stream["httpSettings"] = h2_settings

    return {
        "tag": tag,
        "protocol": ep.protocol,
        "settings": {"vnext": [{"address": ep.address, "port": ep.port, "users": [user]}]}
        if ep.protocol in {"vless", "vmess"}
        else (
            {"servers": [{"address": ep.address, "port": ep.port, **user}]}
            if ep.protocol in {"trojan", "shadowsocks"}
            else {}
        ),
        "streamSettings": stream,
    }


def render_xray_subscription(endpoints: list[Endpoint]) -> str:
    outbounds = [build_xray_outbound(ep, f"{ep.remark} [{idx + 1}]") for idx, ep in enumerate(endpoints)]
    outbounds.append({"tag": "direct", "protocol": "freedom", "settings": {}})
    return json.dumps({"outbounds": outbounds}, ensure_ascii=False, indent=2)
