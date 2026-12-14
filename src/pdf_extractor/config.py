"""Configuration loading for pdf_extractor."""

from __future__ import annotations

import os
from pathlib import Path

from dotenv import load_dotenv
from pydantic import BaseModel


class Settings(BaseModel):
    """Runtime settings for OCR, HTTP service, and OpenAI-compatible LLM extraction."""

    llm_base_url: str = "https://api.deepseek.com"
    llm_api_key: str = ""
    llm_model: str = "deepseek-flash"
    llm_temperature: float = 0.0
    llm_timeout: float = 120.0
    ocr_base_url: str = "http://192.168.51.50:8780"
    ocr_model: str = "paddle-v6-medium-gpu"
    ocr_dpi: int = 200
    ocr_timeout: float = 300.0
    ocr_max_concurrency: int = 6
    pdf_max_size_mb: int = 50
    pdf_fetch_timeout: float = 60.0
    pdf_allowed_hosts: tuple[str, ...] = ()
    pdf_allow_private_network: bool = True
    pdf_local_root: Path | None = None


def _parse_optional_path_env(name: str) -> Path | None:
    """Parse an optional filesystem path from an environment variable."""
    raw = os.getenv(name, "").strip()
    return Path(raw).expanduser() if raw else None


def _parse_bool_env(name: str, default: bool) -> bool:
    """Parse an environment variable into a boolean flag."""
    raw = os.getenv(name)
    if raw is None or not raw.strip():
        return default
    normalized = raw.strip().lower()
    if normalized in {"1", "true", "yes", "on"}:
        return True
    if normalized in {"0", "false", "no", "off"}:
        return False
    raise ValueError(f"Invalid boolean value for {name}: {raw!r}")


def _parse_host_list_env(name: str) -> tuple[str, ...]:
    """Parse a comma-separated hostname allowlist from an environment variable."""
    raw = os.getenv(name, "")
    return tuple(host.strip().lower() for host in raw.split(",") if host.strip())


def load_settings(env_file: Path | None = None) -> Settings:
    """Load settings from optional .env file and environment variables."""
    if env_file is not None:
        load_dotenv(dotenv_path=env_file, override=True)
    else:
        default_env = Path(".env")
        if not default_env.exists():
            default_env = Path(__file__).resolve().parents[2] / ".env"
        if default_env.exists():
            load_dotenv(dotenv_path=default_env, override=True)

    return Settings(
        llm_base_url=os.getenv("LLM_BASE_URL", "https://api.deepseek.com"),
        llm_api_key=os.getenv("LLM_API_KEY", ""),
        llm_model=os.getenv("LLM_MODEL", "deepseek-flash"),
        llm_temperature=float(os.getenv("LLM_TEMPERATURE", "0.0")),
        llm_timeout=float(os.getenv("LLM_TIMEOUT", "120")),
        ocr_base_url=os.getenv("OCR_BASE_URL", "http://192.168.51.50:8780").rstrip("/"),
        ocr_model=os.getenv("OCR_MODEL", "paddle-v6-medium-gpu"),
        ocr_dpi=int(os.getenv("OCR_DPI", "200")),
        ocr_timeout=float(os.getenv("OCR_TIMEOUT", "300")),
        ocr_max_concurrency=int(os.getenv("OCR_MAX_CONCURRENCY", "6")),
        pdf_max_size_mb=int(os.getenv("PDF_MAX_SIZE_MB", "50")),
        pdf_fetch_timeout=float(os.getenv("PDF_FETCH_TIMEOUT", "60")),
        pdf_allowed_hosts=_parse_host_list_env("PDF_ALLOWED_HOSTS"),
        pdf_allow_private_network=_parse_bool_env("PDF_ALLOW_PRIVATE_NETWORK", True),
        pdf_local_root=_parse_optional_path_env("PDF_LOCAL_ROOT"),
    )
