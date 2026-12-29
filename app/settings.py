"""Application settings, read from environment variables and an optional .env file.

Secrets (the AI key) live only here: they are never written to the database,
returned by the API or included in an error message.
"""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import urlparse

ROOT = Path(__file__).resolve().parent.parent


def _read_env_file(path: Path) -> dict[str, str]:
    values: dict[str, str] = {}
    if not path.exists():
        return values
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        values[key.strip()] = value.strip().strip('"').strip("'")
    return values


def _flag(value: str, default: bool) -> bool:
    return default if value == "" else value.lower() in {"1", "true", "yes", "on"}


@dataclass(frozen=True)
class Settings:
    db_path: Path = ROOT / "var" / "sentinel.db"
    config_path: Path = ROOT / "config" / "detection.yaml"
    data_dir: Path = ROOT / "data"
    demo_password: str = field(default="", repr=False)
    ai_provider: str = "template"
    ai_api_key: str = field(default="", repr=False)
    ai_model: str = "claude-sonnet-5-6"
    ai_base_url: str = ""
    ai_timeout: float = 60.0
    ai_max_tokens: int = 4000
    ai_auto_analyse: bool = False
    host: str = "127.0.0.1"
    port: int = 8000
    seed_demo: bool = True
    max_upload_bytes: int = 5 * 1024 * 1024
    max_upload_rows: int = 50_000
    session_hours: int = 4

    @property
    def uses_llm(self) -> bool:
        return self.ai_provider != "template"

    def ai_problem(self) -> str | None:
        """Explain in plain words why the configured provider cannot be used."""
        if self.ai_provider == "template":
            return None
        if self.ai_provider not in {"anthropic", "openai_compatible"}:
            return f"Unknown AI_PROVIDER '{self.ai_provider}'."
        if not self.ai_model:
            return "AI_MODEL is empty."
        if self.ai_provider == "anthropic" and not self.ai_api_key:
            return "AI_API_KEY is empty."
        if self.ai_provider == "openai_compatible" and not self.ai_base_url:
            return "AI_BASE_URL is empty."
        if self.ai_base_url:
            url = urlparse(self.ai_base_url)
            local = url.hostname in {"localhost", "127.0.0.1", "::1"}
            if url.scheme != "https" and not (url.scheme == "http" and local):
                return "AI_BASE_URL must use https (http is accepted for localhost only)."
        return None


def load_settings() -> Settings:
    env = {**_read_env_file(ROOT / ".env"), **os.environ}
    get = lambda key, default="": env.get(key, default) or default  # noqa: E731
    return Settings(
        db_path=Path(get("SENTINEL_DB_PATH", str(ROOT / "var" / "sentinel.db"))),
        demo_password=get("SENTINEL_DEMO_PASSWORD"),
        ai_provider=get("AI_PROVIDER", "template").lower(),
        ai_api_key=get("AI_API_KEY"),
        ai_model=get("AI_MODEL", "claude-sonnet-5-6"),
        ai_base_url=get("AI_BASE_URL").rstrip("/"),
        ai_timeout=float(get("AI_TIMEOUT_SECONDS", "60")),
        ai_max_tokens=int(get("AI_MAX_TOKENS", "4000")),
        ai_auto_analyse=_flag(get("AI_AUTO_ANALYSE"), False),
        host=get("SENTINEL_HOST", "127.0.0.1"),
        port=int(get("SENTINEL_PORT", "8000")),
        seed_demo=_flag(get("SENTINEL_SEED_DEMO"), True),
    )
