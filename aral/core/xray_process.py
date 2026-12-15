from __future__ import annotations

import subprocess
from pathlib import Path

from aral.config import settings


class LocalXrayProcess:
    """Optional supervisor for a local Xray binary. No-op when XRAY_BINARY is unset."""

    def __init__(self) -> None:
        self._proc: subprocess.Popen | None = None

    @property
    def enabled(self) -> bool:
        return bool(settings.xray_binary)

    def start(self) -> None:
        if not self.enabled or self._proc is not None and self._proc.poll() is None:
            return
        if not settings.xray_config_path.exists():
            return
        try:
            self._proc = subprocess.Popen(
                [settings.xray_binary, "run", "-c", str(settings.xray_config_path)],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
        except OSError:
            self._proc = None

    def restart(self) -> None:
        if not self.enabled:
            return
        if self._proc is not None and self._proc.poll() is None:
            self._proc.terminate()
            try:
                self._proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                self._proc.kill()
        self._proc = None
        self.start()

    def ensure(self) -> None:
        if self.enabled and (self._proc is None or self._proc.poll() is not None):
            self.start()

    def stop(self) -> None:
        if self._proc is not None and self._proc.poll() is None:
            self._proc.terminate()
            try:
                self._proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                self._proc.kill()
        self._proc = None

    @property
    def running(self) -> bool:
        return self._proc is not None and self._proc.poll() is None


xray_process = LocalXrayProcess()

__all__ = ["LocalXrayProcess", "Path", "xray_process"]
