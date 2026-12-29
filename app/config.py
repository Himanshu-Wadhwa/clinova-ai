"""Runtime configuration and the explicit Phase-boundary error type.

`APP_MODE` is the single switch that keeps this repository demoable without
credentials. Phase 0 implements `fixture`; `staging` and `live` parse but are
refused at service construction so that no caller can silently take an
unfinished path and mistake its output for real clinical data.
"""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

AppMode = Literal["fixture", "staging", "live"]
SessionBackend = Literal["memory", "postgres"]

REPO_ROOT = Path(__file__).resolve().parent.parent

#: Modes whose implementation is intentionally deferred to a later phase.
_DEFERRED_MODES: dict[str, int] = {"staging": 1, "live": 2}


class ClinovaError(Exception):
    """Base class for every error Clinova raises deliberately."""

    code: str = "clinova_error"
    http_status: int = 500


class PhaseBoundaryError(ClinovaError):
    """Raised when a code path belongs to a phase that is not built yet."""

    code = "phase_not_implemented"
    http_status = 501

    def __init__(self, phase: int, feature: str) -> None:
        self.phase = phase
        self.feature = feature
        super().__init__(
            f"{feature} is not implemented in Phase 0; it is scheduled for "
            f"Phase {phase}. Run with APP_MODE=fixture to use bundled data."
        )


class ConfigError(ClinovaError):
    """Raised for invalid or unusable configuration."""

    code = "config_error"
    http_status = 400


class Settings(BaseSettings):
    """Environment-driven settings. Safe defaults only - no required secrets."""

    model_config = SettingsConfigDict(
        env_file=REPO_ROOT / ".env",
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
    )

    app_mode: AppMode = "fixture"
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR"] = "INFO"

    host: str = "127.0.0.1"
    port: int = Field(default=8000, ge=1, le=65535)

    #: Empty in Phase 0. Phase 1 ingest / Alembic require a Postgres+pgvector URL.
    database_url: str = ""
    session_backend: SessionBackend = "memory"

    fixtures_dir: Path = REPO_ROOT / "fixtures"

    #: Optional override so the Streamlit UI can target a running API.
    api_base_url: str = ""

    #: Bounded ingest caps so a first Neon/local load stays demo-sized.
    ingest_ct_page_size: int = Field(default=10, ge=1, le=100)
    ingest_ct_max_pages: int = Field(default=2, ge=1, le=50)
    ingest_fda_limit: int = Field(default=5, ge=1, le=100)
    #: TLS verify for public source fetches. Set false only behind a corporate
    #: SSL-inspecting proxy when the org CA is not in the Python trust store.
    #: GitHub Actions must keep the default (true).
    ingest_ssl_verify: bool = True

    @field_validator("app_mode", mode="before")
    @classmethod
    def _normalise_mode(cls, value: object) -> object:
        return value.strip().lower() if isinstance(value, str) else value

    @field_validator("log_level", mode="before")
    @classmethod
    def _normalise_level(cls, value: object) -> object:
        return value.strip().upper() if isinstance(value, str) else value

    @field_validator("fixtures_dir", mode="before")
    @classmethod
    def _resolve_fixtures_dir(cls, value: object) -> object:
        return Path(value).expanduser().resolve() if isinstance(value, str) else value

    @property
    def is_fixture(self) -> bool:
        return self.app_mode == "fixture"

    def require_supported_mode(self) -> None:
        """Refuse modes whose implementation belongs to a later phase."""
        deferred_phase = _DEFERRED_MODES.get(self.app_mode)
        if deferred_phase is not None:
            raise PhaseBoundaryError(deferred_phase, f"APP_MODE={self.app_mode}")


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Process-wide settings singleton."""
    return Settings()


def reset_settings_cache() -> None:
    """Drop the cached Settings object. Used by tests that vary the environment."""
    get_settings.cache_clear()
