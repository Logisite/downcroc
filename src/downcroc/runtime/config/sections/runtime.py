from __future__ import annotations

from typing import Literal
from urllib.parse import urlsplit

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    field_validator,
    model_validator,
)

from downcroc.runtime.config.schema_common import LOOPBACK, RESTART


class DaemonSettings(BaseModel):
    model_config = ConfigDict(extra="forbid")

    host: str = Field(
        default="127.0.0.1",
        description="Loopback address the HTTP API binds to.",
        json_schema_extra=RESTART,
    )
    port: int = Field(
        default=8765,
        ge=1024,
        le=65535,
        description="TCP port for the HTTP API.",
        json_schema_extra=RESTART,
    )
    start_timeout_s: float = Field(
        default=60.0,
        gt=0,
        le=120,
        description="Seconds to wait for a detached daemon to become healthy.",
    )
    stop_timeout_s: float = Field(
        default=15.0,
        gt=0,
        le=120,
        description="Seconds to wait for a daemon to stop before killing it.",
    )

    @field_validator("host")
    @classmethod
    def loopback_only(cls, value: str) -> str:
        if value not in LOOPBACK:
            raise ValueError("must be a loopback address")
        return value


class LoggingSettings(BaseModel):
    model_config = ConfigDict(extra="forbid")

    level: Literal["debug", "info", "warning", "error"] = Field(
        default="info",
        description="Minimum log level written to the daemon log.",
    )
    max_bytes: int = Field(
        default=10_485_760,
        ge=65_536,
        description="Maximum size of one log file before rotation.",
        json_schema_extra=RESTART,
    )
    backups: int = Field(
        default=5,
        ge=1,
        le=50,
        description="Number of rotated log files to keep.",
        json_schema_extra=RESTART,
    )


class RetentionSettings(BaseModel):
    model_config = ConfigDict(extra="forbid")

    check_s: float = Field(
        default=3600.0,
        ge=0.05,
        le=86_400,
        description="Seconds between retention passes.",
    )
    jobs_days: int = Field(
        default=30,
        ge=1,
        le=3650,
        description="Days to keep the content of finished jobs.",
    )
    jobs_metadata_days: int = Field(
        default=0,
        ge=0,
        le=3650,
        description=(
            "Days to keep finished job rows and their threading ids; "
            "0 keeps them until jobs_max or an explicit delete."
        ),
    )
    jobs_max: int = Field(
        default=1_000_000,
        ge=1,
        le=1_000_000,
        description="Maximum finished job rows to keep.",
    )
    mail_days: int = Field(
        default=90,
        ge=1,
        le=3650,
        description="Days to keep inbound message bodies and attachments.",
    )
    hourly_days: int = Field(
        default=90,
        ge=1,
        le=3650,
        description="Days to keep hourly activity rows.",
    )
    daily_days: int = Field(
        default=730,
        ge=1,
        le=3650,
        description="Days to keep daily activity rows.",
    )


class CliSettings(BaseModel):
    model_config = ConfigDict(extra="forbid")

    timeout_s: float = Field(
        default=10.0,
        gt=0,
        le=60,
        description="Seconds a CLI request waits for the daemon.",
    )
    page_lines: int = Field(
        default=40,
        ge=0,
        le=10_000,
        description="Lines before interactive output is paged; 0 disables paging.",
    )
    glyphs: Literal["auto", "nerd", "ascii"] = Field(
        default="auto",
        description="Glyph set: auto, nerd, or ascii.",
    )
    tables: bool = Field(
        default=True,
        description=(
            "Always draw boxed tables. Set false to fall back to stacked fields "
            "when the terminal is too narrow for the grid."
        ),
    )
    list_order: Literal["newest_first", "oldest_first"] = Field(
        default="newest_first",
        description="Default row order for list commands.",
    )
    update_check: bool = Field(
        default=True,
        description=(
            "Check GitHub for a newer release on CLI commands and show an "
            "update-available footer."
        ),
    )
    update_check_interval_s: int = Field(
        default=86400,
        ge=60,
        le=604800,
        description="Minimum seconds between GitHub update checks.",
    )


class BackfillSettings(BaseModel):
    model_config = ConfigDict(extra="forbid")

    enabled: bool = Field(
        default=True,
        description="Whether the Gmail provider thread id backfill worker runs.",
    )
    page_size: int = Field(
        default=50,
        ge=1,
        le=10_000,
        description="Holes pulled from the database per drain turn.",
    )
    max_accounts: int = Field(
        default=1,
        ge=1,
        le=64,
        description="Accounts drained in parallel lanes.",
    )
    max_concurrency: int = Field(
        default=2,
        ge=1,
        le=16,
        description="In-flight lookups within one account.",
    )
    jitter_s: float = Field(
        default=2.0,
        ge=0,
        le=3600,
        description="Minimum seconds between API or IMAP calls on one lane.",
    )
    jitter_max_s: float = Field(
        default=5.0,
        ge=0,
        le=3600,
        description="Upper bound of the call jitter.",
    )
    retry_after_days: int = Field(
        default=7,
        ge=0,
        le=365,
        description=(
            "Days of repeated lookup errors before a hole is marked unresolved. "
            "Confirmed absence is terminal after settle_s instead."
        ),
    )
    settle_s: float = Field(
        default=900.0,
        ge=0,
        le=2_678_400,
        description=(
            "Seconds after the send before a full-scope miss is treated as absence. "
            "Covers Gmail search indexing, not a multi-day wait."
        ),
    )
    retry_base_s: float = Field(
        default=60.0,
        ge=0,
        le=86_400,
        description="First delay before retrying an ambiguous or failed lookup.",
    )
    retry_max_s: float = Field(
        default=21_600.0,
        ge=0,
        le=604_800,
        description="Upper bound of the exponential lookup retry delay.",
    )
    recheck_s: float = Field(
        default=3600.0,
        ge=0.05,
        le=86_400,
        description="Idle-mode hole re-check interval.",
    )
    imap_chunk: int = Field(
        default=500,
        ge=1,
        le=10_000,
        description="UIDs per IMAP FETCH chunk in the bulk sweep.",
    )
    imap_min_holes: int = Field(
        default=5,
        ge=1,
        le=100_000,
        description="Below this hole count, skip the IMAP sweep and use API search.",
    )
    startup_delay_s: float = Field(
        default=30.0,
        ge=0,
        le=3600,
        description="Daemon-start stagger before the first hole count.",
    )
    pass_cooldown_s: float = Field(
        default=300.0,
        ge=0,
        le=86_400,
        description="Wait after a drain turn that filled no holes.",
    )

    @model_validator(mode="after")
    def ordered_jitter(self) -> BackfillSettings:
        if self.jitter_max_s < self.jitter_s:
            raise ValueError("jitter_max_s must be at least jitter_s")
        if self.retry_max_s < self.retry_base_s:
            raise ValueError("retry_max_s must be at least retry_base_s")
        return self


class WebSettings(BaseModel):
    model_config = ConfigDict(extra="forbid")

    session_ttl_s: float = Field(
        default=43_200.0,
        gt=0,
        le=604_800.0,
        description="Seconds a browser session stays valid.",
    )
    nonce_ttl_s: float = Field(
        default=300.0,
        gt=0,
        le=3_600.0,
        description="Seconds a one-time browser sign-in nonce stays valid.",
    )
    dev_origins: list[str] = Field(
        default_factory=list,
        description=(
            "Extra loopback origins allowed for browser development, such as a "
            "Vite dev server. Empty by default."
        ),
    )

    @field_validator("dev_origins")
    @classmethod
    def loopback_origins(cls, value: list[str]) -> list[str]:
        for origin in value:
            parts = urlsplit(origin)
            if parts.scheme != "http":
                raise ValueError("dev origins must be http origins")
            if parts.hostname not in {"127.0.0.1", "localhost", "::1"}:
                raise ValueError("dev origins must be loopback origins")
            if parts.path not in ("", "/"):
                raise ValueError("dev origins must not carry a path")
        return value
