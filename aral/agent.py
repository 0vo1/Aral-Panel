"""ARAL node agent.

Runs next to an Xray binary on a worker node. Pulls the desired config from
the panel over signed HTTP, supervises the local Xray process, and reports
per-user traffic read from Xray's stats API.

Environment:
  ARAL_PANEL_URL   e.g. https://panel.example.com
  ARAL_NODE_NAME   node name in the panel
  ARAL_NODE_ID     numeric node id in the panel (optional if AGENT_DIR/node_id exists)
  ARAL_NODE_SECRET node secret from the panel
  ARAL_AGENT_DIR   working dir (default /data/aral-agent)
  XRAY_BINARY      path to xray (default "xray")
  ARAL_AGENT_INTERVAL seconds between syncs (default 10)
"""

from __future__ import annotations

import json
import logging
import os
import subprocess
import time
import urllib.error
import urllib.request
from pathlib import Path

from aral.security import sign_node_request

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s agent: %(message)s")
logger = logging.getLogger("aral.agent")

PANEL_URL = os.getenv("ARAL_PANEL_URL", "http://127.0.0.1:8000").rstrip("/")
NODE_NAME = os.getenv("ARAL_NODE_NAME", "")
NODE_SECRET = os.getenv("ARAL_NODE_SECRET", "")
AGENT_DIR = Path(os.getenv("ARAL_AGENT_DIR", "/data/aral-agent"))
XRAY_BINARY = os.getenv("XRAY_BINARY", "xray")
XRAY_API = os.getenv("ARAL_XRAY_API", "127.0.0.1:10085")
INTERVAL = int(os.getenv("ARAL_AGENT_INTERVAL", "10"))


def _request(method: str, path: str, payload: dict | None = None) -> dict:
    body = json.dumps(payload).encode() if payload is not None else b""
    ts = int(time.time())
    # node id is not known to the agent; panel signs with node.id, so the agent
    # looks up its id once via the panel at startup.
    signature = sign_node_request(NODE_SECRET, _node_id(), ts, body)
    headers = {
        "Content-Type": "application/json",
        "X-Aral-Node": NODE_NAME,
        "X-Aral-Timestamp": str(ts),
        "X-Aral-Signature": signature,
    }
    req = urllib.request.Request(PANEL_URL + path, data=body if method != "GET" else None, headers=headers, method=method)
    with urllib.request.urlopen(req, timeout=30) as resp:
        raw = resp.read()
    return json.loads(raw) if raw else {}


_NODE_ID: int | None = None


def _node_id() -> int:
    assert _NODE_ID is not None
    return _NODE_ID


def _load_node_id() -> int:
    """Node id comes from ARAL_NODE_ID or from a small file written at setup."""
    env_id = os.getenv("ARAL_NODE_ID", "").strip()
    if env_id:
        return int(env_id)
    path = AGENT_DIR / "node_id"
    if path.exists():
        return int(path.read_text().strip())
    raise RuntimeError(f"Missing {path}. Create it with the numeric node id from the panel.")


class XraySupervisor:
    def __init__(self) -> None:
        self.proc: subprocess.Popen | None = None
        self.version: str | None = None
        self.config_path = AGENT_DIR / "xray_config.json"

    def apply(self, version: str, config: dict) -> None:
        if version == self.version and self.proc is not None and self.proc.poll() is None:
            return
        tmp = self.config_path.with_suffix(".tmp")
        tmp.write_text(json.dumps(config, indent=2))
        os.replace(tmp, self.config_path)
        self.restart()
        self.version = version

    def restart(self) -> None:
        if self.proc is not None and self.proc.poll() is None:
            self.proc.terminate()
            try:
                self.proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                self.proc.kill()
        try:
            self.proc = subprocess.Popen(
                [XRAY_BINARY, "run", "-c", str(self.config_path)],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            logger.info("xray restarted (pid=%s)", self.proc.pid)
        except OSError as exc:
            logger.error("cannot start xray: %s", exc)
            self.proc = None

    def ensure(self) -> None:
        if self.proc is None or self.proc.poll() is not None:
            self.restart()


def collect_usage() -> dict[str, dict[str, int]]:
    """Query per-user traffic from the local Xray stats API and reset counters."""
    cmd = [XRAY_BINARY, "api", "statsquery", f"--server={XRAY_API}", "-pattern", "user>>>", "-reset"]
    try:
        out = subprocess.run(cmd, capture_output=True, text=True, timeout=15, check=True).stdout
    except (OSError, subprocess.SubprocessError) as exc:
        logger.debug("stats query failed: %s", exc)
        return {}
    usage: dict[str, dict[str, int]] = {}
    try:
        data = json.loads(out or "{}")
    except json.JSONDecodeError:
        return {}
    for stat in data.get("stat") or []:
        name = stat.get("name", "")
        parts = name.split(">>>")
        if len(parts) != 4 or parts[0] != "user":
            continue
        _, username, _, direction = parts
        value = int(stat.get("value") or 0)
        entry = usage.setdefault(username, {"up": 0, "down": 0})
        if direction == "uplink":
            entry["up"] += value
        elif direction == "downlink":
            entry["down"] += value
    return usage


def main() -> None:
    global _NODE_ID
    if not NODE_NAME or not NODE_SECRET:
        raise SystemExit("ARAL_NODE_NAME and ARAL_NODE_SECRET are required")
    AGENT_DIR.mkdir(parents=True, exist_ok=True)
    _NODE_ID = _load_node_id()
    supervisor = XraySupervisor()
    while True:
        try:
            desired = _request("GET", "/agent/v1/config")
            supervisor.apply(desired["version"], desired["config"])
            if supervisor.proc is None or supervisor.proc.poll() is not None:
                supervisor.ensure()
            usage = collect_usage()
            online = list(usage.keys())
            _request(
                "POST",
                "/agent/v1/usage",
                {"users": usage, "online": online} if usage else {"users": {}, "online": []},
            )
            _request(
                "POST",
                "/agent/v1/heartbeat",
                {"version": desired["version"], "message": "ok"},
            )
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            logger.warning("panel unreachable: %s", exc)
        except Exception:  # noqa: BLE001
            logger.exception("agent loop error")
        time.sleep(INTERVAL)


if __name__ == "__main__":
    main()
