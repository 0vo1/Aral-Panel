from __future__ import annotations

import logging
import subprocess
from pathlib import Path

from aral.config import settings

logger = logging.getLogger("aral.xray")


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
        log_handle = None
        log_path: Path = settings.data_dir / "xray.log"
        try:
            log_handle = open(log_path, "ab", buffering=0)
            log_handle.write(b"\n--- [aral] starting xray ---\n")
        except OSError:
            log_handle = None
        try:
            self._proc = subprocess.Popen(
                [settings.xray_binary, "run", "-c", str(settings.xray_config_path)],
                stdin=subprocess.DEVNULL,
                stdout=log_handle if log_handle is not None else subprocess.DEVNULL,
                stderr=subprocess.STDOUT,
                cwd=str(settings.data_dir),
            )
        except OSError as exc:
            logger.warning("cannot start xray (%s): %s", settings.xray_binary, exc)
            self._proc = None
        finally:
            if log_handle is not None:
                log_handle.close()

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
        if not self.enabled:
            return
        if self._proc is None or self._proc.poll() is not None:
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
