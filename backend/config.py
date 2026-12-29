"""Application configuration via pydantic-settings.

Never logs or exposes secret values.
"""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


DEFAULT_ALLOWED_ISSUER_DOMAINS: tuple[str, ...] = (
    "hdfcbank.com",
    "hdfc.bank.in",
    "sbicard.com",
    "sbi.co.in",
    "sbi.bank.in",
    "icicibank.com",
    "icici.bank.in",
    "axisbank.com",
    "axis.bank.in",
    "kotak.com",
    "kotak.bank.in",
    "idfcfirstbank.com",
    "idfcfirst.bank.in",
    "sc.com",
    "sc.bank.in",
    "aubank.in",
    "au.bank.in",
    "rbi.org.in",
)


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
    )

    crashlab_env: Literal["development", "test", "production"] = "development"
    crashlab_data_dir: Path = Path("./data")
    crashlab_static_dir: Path = Path("./frontend/dist")
    crashlab_log_level: str = "INFO"

    # Gemini API (Google Gen AI SDK >= 3.8.0, Interactions API on stable v1)
    gemini_api_key: SecretStr | None = Field(default=None, validation_alias="GEMINI_API_KEY")
    google_api_key: SecretStr | None = Field(default=None, validation_alias="GOOGLE_API_KEY")
    gemini_api_version: str = Field(default="v1", validation_alias="GEMINI_API_VERSION")
    gemini_model_primary: str = Field(
        default="gemini-helium", validation_alias="GEMINI_MODEL_PRIMARY"
    )
    gemini_model_reasoning: str = Field(
        default="gemini-4-carbon", validation_alias="GEMINI_MODEL_REASONING"
    )
    gemini_store_interactions: bool = Field(
        default=False, validation_alias="GEMINI_STORE_INTERACTIONS"
    )
    gemini_timeout_seconds: int = Field(default=120, validation_alias="GEMINI_TIMEOUT_SECONDS")

    # Acquisition & security bounds
    crashlab_max_pdf_bytes: int = 15 * 1024 * 1024  # 15 MiB
    crashlab_max_pdf_pages: int = 60
    crashlab_render_dpi: int = 144
    crashlab_max_render_pixels: int = 12_000_000
    crashlab_fetch_timeout_seconds: float = 25.0
    crashlab_max_redirects: int = 5
    crashlab_playwright_timeout_ms: int = 30_000
    crashlab_enable_playwright: bool = True
    crashlab_allowed_issuer_domains: str = ",".join(DEFAULT_ALLOWED_ISSUER_DOMAINS)
    crashlab_cors_origins: str = "http://localhost:5173,http://127.0.0.1:5173"

    # Rate limiting & concurrency guards
    crashlab_rate_limit_enabled: bool = True
    crashlab_rate_limit_window_seconds: int = 60
    crashlab_rate_limit_general_requests: int = 120
    crashlab_rate_limit_expensive_requests: int = 20
    crashlab_max_concurrent_expensive: int = 4
    crashlab_concurrency_wait_seconds: float = 0.0
    crashlab_trust_proxy_headers: bool = False

    # Bounded artifact / cache TTLs (hours)
    crashlab_cache_prune_on_startup: bool = True
    crashlab_tmp_ttl_hours: int = 24
    crashlab_page_cache_ttl_hours: int = 168
    crashlab_report_ttl_hours: int = 72
    crashlab_orphan_doc_ttl_hours: int = 168

    # Safe startup demo seed (disabled automatically when crashlab_env == "test")
    crashlab_auto_seed_demo: bool = True

    @field_validator("crashlab_max_pdf_bytes")
    @classmethod
    def _cap_pdf_bytes(cls, v: int) -> int:
        if v <= 0 or v > 50 * 1024 * 1024:
            raise ValueError("crashlab_max_pdf_bytes must be between 1 and 52428800")
        return v

    @field_validator("crashlab_max_pdf_pages")
    @classmethod
    def _cap_pdf_pages(cls, v: int) -> int:
        if v <= 0 or v > 250:
            raise ValueError("crashlab_max_pdf_pages must be between 1 and 250")
        return v

    @field_validator(
        "crashlab_rate_limit_window_seconds",
        "crashlab_rate_limit_general_requests",
        "crashlab_rate_limit_expensive_requests",
        "crashlab_max_concurrent_expensive",
        "crashlab_tmp_ttl_hours",
        "crashlab_page_cache_ttl_hours",
        "crashlab_report_ttl_hours",
        "crashlab_orphan_doc_ttl_hours",
    )
    @classmethod
    def _must_be_positive(cls, v: int) -> int:
        if v <= 0:
            raise ValueError("Rate limit, concurrency, and TTL settings must be positive integers")
        return v

    @property
    def allowed_issuer_domains(self) -> tuple[str, ...]:
        domains = []
        for raw in self.crashlab_allowed_issuer_domains.split(","):
            d = raw.strip().lower().rstrip(".")
            if d and "*" not in d and "/" not in d:
                domains.append(d)
        return tuple(dict.fromkeys(domains))

    @property
    def cors_origins(self) -> list[str]:
        return [o.strip() for o in self.crashlab_cors_origins.split(",") if o.strip()]

    @property
    def effective_gemini_api_key(self) -> str | None:
        if self.gemini_api_key and self.gemini_api_key.get_secret_value().strip():
            return self.gemini_api_key.get_secret_value().strip()
        if self.google_api_key and self.google_api_key.get_secret_value().strip():
            return self.google_api_key.get_secret_value().strip()
        return None

    @property
    def has_gemini_credentials(self) -> bool:
        return self.effective_gemini_api_key is not None

    @property
    def documents_dir(self) -> Path:
        return self.crashlab_data_dir / "documents"

    @property
    def pages_dir(self) -> Path:
        return self.crashlab_data_dir / "pages"

    @property
    def reports_dir(self) -> Path:
        return self.crashlab_data_dir / "reports"

    @property
    def tmp_dir(self) -> Path:
        return self.crashlab_data_dir / "tmp"

    @property
    def registry_db_path(self) -> Path:
        return self.crashlab_data_dir / "registry.db"

    def ensure_dirs(self) -> None:
        self.crashlab_data_dir.mkdir(parents=True, exist_ok=True)
        self.documents_dir.mkdir(parents=True, exist_ok=True)
        self.pages_dir.mkdir(parents=True, exist_ok=True)
        self.reports_dir.mkdir(parents=True, exist_ok=True)
        self.tmp_dir.mkdir(parents=True, exist_ok=True)


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()
