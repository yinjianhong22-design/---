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
    ocr_dpi: int = 200
    ocr_max_concurrency: int = 2
    max_upload_mb: int = 50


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
        ocr_dpi=int(os.getenv("OCR_DPI", "200")),
        ocr_max_concurrency=int(os.getenv("OCR_MAX_CONCURRENCY", "2")),
        max_upload_mb=int(os.getenv("MAX_UPLOAD_MB", "50")),
    )
