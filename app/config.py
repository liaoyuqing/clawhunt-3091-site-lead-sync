"""Runtime configuration.

Every connection string, credential and endpoint is read from the process
environment.  Nothing is hard-coded and no default secret exists.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field


class ConfigurationError(RuntimeError):
    """Raised when a required environment variable is missing."""


def _required(name: str) -> str:
    value = os.environ.get(name, "").strip()
    if not value:
        raise ConfigurationError(f"environment variable {name} is required")
    return value


@dataclass(frozen=True)
class Settings:
    """Application settings resolved from environment variables."""

    database_url: str
    lead_pool_url: str
    site_admin_token: str
    lead_pool_timeout_seconds: float = 5.0
    retry_delays_seconds: tuple[int, ...] = field(default=(60, 300, 1800))

    @classmethod
    def from_env(cls) -> "Settings":
        return cls(
            database_url=_required("DATABASE_URL"),
            lead_pool_url=_required("LEAD_POOL_URL").rstrip("/"),
            site_admin_token=_required("SITE_ADMIN_TOKEN"),
            lead_pool_timeout_seconds=float(
                os.environ.get("LEAD_POOL_TIMEOUT_SECONDS", "5")
            ),
        )
