import os
import secrets
from pathlib import Path

from dotenv import load_dotenv  # type: ignore  # optional; see requirements

load_dotenv()


def _env_bool(name: str, default: bool) -> bool:
    raw = os.getenv(name)
    if raw is None:
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


class Settings:
    def __init__(self) -> None:
        self.app_name: str = os.getenv("ARAL_APP_NAME", "ARAL")
        self.host: str = os.getenv("HOST", "0.0.0.0")
        self.port: int = int(os.getenv("PORT", "8000"))
        self.data_dir: Path = Path(os.getenv("ARAL_DATA_DIR", "/data"))
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.trusted_proxy_headers: bool = _env_bool("TRUSTED_PROXY_HEADERS", False)
        self.debug: bool = _env_bool("DEBUG", False)
        self.jwt_ttl_hours: int = int(os.getenv("ARAL_JWT_TTL_HOURS", "24"))
        self.scheduler_interval: int = int(os.getenv("ARAL_SCHEDULER_INTERVAL", "15"))
        self.xray_binary: str | None = os.getenv("XRAY_BINARY") or None
        self.xray_config_path: Path = self.data_dir / "xray_config.json"
        self.sub_path_prefix: str = os.getenv("ARAL_SUB_PATH_PREFIX", "/sub")
        self.default_server_address: str = os.getenv("ARAL_SERVER_ADDRESS", "127.0.0.1")
        self.default_sub_title: str = os.getenv("ARAL_SUB_TITLE", "ARAL Subscription")
        self.default_support_url: str = os.getenv("ARAL_SUPPORT_URL", "")
        self.default_update_interval_hours: int = int(os.getenv("ARAL_SUB_UPDATE_INTERVAL_HOURS", "12"))
        self.auto_setup: bool = _env_bool("ARAL_AUTO_SETUP", True)

        self.database_url: str = self._resolve_database_url()
        self.secret_key: str = self._resolve_secret()

    def _resolve_database_url(self) -> str:
        raw = os.getenv("DATABASE_URL", "").strip()
        if not raw:
            return f"sqlite+aiosqlite:///{self.data_dir / 'aral.db'}"
        if raw.startswith("postgres://"):
            raw = "postgresql://" + raw[len("postgres://"):]
        if raw.startswith("postgresql://"):
            raw = "postgresql+asyncpg://" + raw[len("postgresql://"):]
        if raw.startswith("sqlite:///"):
            raw = "sqlite+aiosqlite:///" + raw[len("sqlite:///"):]
        return raw

    def _resolve_secret(self) -> str:
        env_secret = os.getenv("ARAL_SECRET_KEY", "").strip()
        if env_secret:
            return env_secret
        path = self.data_dir / "secret.key"
        if path.exists():
            value = path.read_text().strip()
            if value:
                return value
        value = secrets.token_urlsafe(48)
        path.write_text(value)
        try:
            os.chmod(path, 0o600)
        except OSError:
            pass
        return value

    @property
    def is_sqlite(self) -> bool:
        return self.database_url.startswith("sqlite")


settings = Settings()
