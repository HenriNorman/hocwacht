"""Application configuration.

Configuration is loaded once, at application startup, from ``HOCWACHT_*``
environment variables (and an optional local ``.env`` file).  Required values
have no defaults on purpose: a missing secret or dependency URL should stop the
process before the application starts serving traffic.
"""

from __future__ import annotations

import base64
import binascii
from functools import lru_cache
from typing import Literal

from pydantic import Field, SecretStr, ValidationError, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Runtime configuration for Hocwacht."""

    model_config = SettingsConfigDict(
        env_prefix="HOCWACHT_",
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
        validate_default=True,
    )

    # Application ---------------------------------------------------------
    service_name: str = "hocwacht"
    environment: str = "local"
    debug: bool = False
    secret_key: SecretStr = Field(..., min_length=8)
    log_level: str = "INFO"
    log_json: bool = True
    api_v1_prefix: str = "/v1"

    # PostgreSQL ----------------------------------------------------------
    database_url: str = Field(..., min_length=1)
    database_echo: bool = False
    database_pool_size: int = Field(default=5, ge=1)
    database_max_overflow: int = Field(default=10, ge=0)
    database_pool_timeout_seconds: float = Field(default=30.0, gt=0)
    database_pool_recycle_seconds: int = Field(default=1_800, ge=-1)

    # Redis ---------------------------------------------------------------
    redis_url: str = Field(..., min_length=1)
    redis_connect_timeout_seconds: float = Field(default=2.0, gt=0)
    redis_socket_timeout_seconds: float = Field(default=2.0, gt=0)

    # Celery --------------------------------------------------------------
    celery_broker_url: str | None = None
    celery_result_backend: str | None = None

    # S3 / object storage -------------------------------------------------
    s3_endpoint_url: str = Field(..., min_length=1)
    s3_access_key: str = Field(..., min_length=1)
    s3_secret_key: SecretStr = Field(..., min_length=1)
    s3_bucket_payloads: str = Field(..., min_length=1)
    s3_region: str = "us-east-1"
    # Optional externally reachable endpoint used only when generating an S3
    # presigned URL.  The internal endpoint is still used for reads/writes.
    s3_public_endpoint_url: str | None = None

    # Event payload object storage ---------------------------------------
    # Large payloads are written to the object store; small ones stay inline.
    payload_storage_backend: Literal["s3", "local"] = "s3"
    payload_local_path: str = "/tmp/hocwacht-payloads"
    payload_storage_timeout_seconds: float = Field(default=10.0, gt=0)
    payload_object_threshold_bytes: int = Field(default=65_536, ge=0)
    # Downloads are either streamed through the API with a short-lived signed
    # token (default) or redirected to an S3 presigned URL.  SeaweedFS does not
    # enforce presigned URL expiry, so streaming is the safe default.
    payload_download_mode: Literal["stream", "presigned"] = "stream"
    payload_download_ttl_seconds: int = Field(default=60, ge=1, le=3_600)
    # Retention defaults; an organization can override with
    # ``organizations.payload_retention_days`` (0 disables purging).
    payload_retention_days: int = Field(default=30, ge=0)
    payload_orphan_grace_seconds: int = Field(default=3_600, ge=0)
    payload_retention_batch_size: int = Field(default=200, ge=1, le=1_000)
    payload_retention_interval_seconds: float = Field(default=86_400.0, gt=0)

    # Encryption ----------------------------------------------------------
    # Base64-encoded 32-byte key used for AES-GCM at rest.
    encryption_key: SecretStr = Field(..., min_length=44)

    # Destination SSRF policy ---------------------------------------------
    # Local development can opt in to private targets or name an allowlist.
    ssrf_allow_private_targets: bool = False
    ssrf_allow_hosts: str = ""

    # Webhook ingestion ---------------------------------------------------
    webhook_timestamp_tolerance_seconds: int = Field(default=300, ge=1, le=86_400)
    # Per-process admission control.  When this many ingestions are already in
    # flight, new requests are shed immediately with 429 + Retry-After instead
    # of queueing without bound.
    ingest_max_inflight: int = Field(default=100, ge=1, le=10_000)
    ingest_retry_after_seconds: int = Field(default=5, ge=1, le=300)

    # Event inspection ----------------------------------------------------
    # Event lists return only a bounded payload preview; the detail endpoint
    # returns the full stored JSON.
    event_payload_preview_bytes: int = Field(default=512, ge=1, le=65_536)

    # Real-time event stream ---------------------------------------------
    # SSE clients receive a comment heartbeat when no event arrives within the
    # interval.  Each client gets a bounded queue; slow clients are dropped
    # with an explicit notice instead of growing memory without bound.
    stream_heartbeat_seconds: float = Field(default=15.0, gt=0)
    stream_queue_size: int = Field(default=100, ge=1, le=10_000)
    stream_token_ttl_seconds: int = Field(default=60, ge=1, le=3_600)

    # Prometheus metrics -------------------------------------------------
    metrics_enabled: bool = True

    # Routing and outbox --------------------------------------------------
    routing_rules_cache_ttl_seconds: int = Field(default=30, ge=1, le=3_600)
    # Rows claimed per outbox batch.  The dispatcher loops until the outbox is
    # empty (or the per-run cap is hit), so this is a page size, not a cap on
    # how much work a single tick can enqueue.
    outbox_batch_size: int = Field(default=200, ge=1, le=1_000)
    # How often Beat triggers the outbox dispatcher.  Short ticks plus the
    # drain loop keep queueing latency low without one broker message per row.
    outbox_dispatch_interval_seconds: float = Field(default=1.0, gt=0)
    # Upper bound on batches per tick.  This prevents a single dispatcher run
    # from starving other tasks while still letting it drain a large backlog.
    outbox_max_batches_per_run: int = Field(default=50, ge=1, le=1_000)

    # Delivery execution --------------------------------------------------
    # Retry backoff bounds.  Exponential backoff doubles the base delay and is
    # capped; full jitter scales the result by a random fraction.
    delivery_base_delay_seconds: float = Field(default=2.0, ge=0)
    delivery_max_delay_seconds: float = Field(default=300.0, ge=0)
    delivery_jitter: bool = True
    # Store enough of the response body to debug a failure, never the whole
    # thing.  Request headers and destination auth material are never stored.
    delivery_response_body_limit_bytes: int = Field(default=2_048, ge=0, le=1_048_576)
    # Retry scanner cadence and batch size.
    delivery_scan_interval_seconds: float = Field(default=10.0, gt=0)
    delivery_scan_batch_size: int = Field(default=100, ge=1, le=1_000)
    # How long a worker may own a delivery before another run may reclaim it.
    delivery_lock_timeout_seconds: int = Field(default=300, ge=1)
    # How long an enqueued retry waits before the scanner may enqueue it again
    # if the broker message was lost.
    delivery_queue_lease_seconds: int = Field(default=60, ge=1)

    # Operational behaviour ----------------------------------------------
    readiness_timeout_seconds: float = Field(default=3.0, gt=0)
    shutdown_timeout_seconds: float = Field(default=30.0, gt=0)

    @field_validator("encryption_key")
    @classmethod
    def _validate_encryption_key(cls, value: SecretStr) -> SecretStr:
        raw = value.get_secret_value().strip()
        try:
            decoded = base64.b64decode(raw, validate=True)
        except (binascii.Error, ValueError):
            raise ValueError("HOCWACHT_ENCRYPTION_KEY must be valid base64") from None
        if len(decoded) != 32:
            raise ValueError("HOCWACHT_ENCRYPTION_KEY must decode to exactly 32 bytes")
        return value

    @property
    def ssrf_allow_host_set(self) -> frozenset[str]:
        """Return the lowercase hostnames/IPs explicitly allowed for SSRF."""
        return frozenset(
            host.strip().lower()
            for host in self.ssrf_allow_hosts.split(",")
            if host.strip()
        )

    @field_validator("log_level")
    @classmethod
    def _normalise_log_level(cls, value: str) -> str:
        level = value.upper()
        if level not in {"DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"}:
            raise ValueError(
                "HOCWACHT_LOG_LEVEL must be one of DEBUG, INFO, WARNING, ERROR or CRITICAL"
            )
        return level

    @field_validator("environment")
    @classmethod
    def _normalise_environment(cls, value: str) -> str:
        value = value.strip().lower()
        if not value:
            raise ValueError("HOCWACHT_ENVIRONMENT must not be empty")
        return value

    @field_validator("database_url")
    @classmethod
    def _normalise_database_url(cls, value: str) -> str:
        """Normalise legacy PostgreSQL URLs to the installed psycopg driver."""
        value = value.strip()
        if value.startswith("postgres://"):
            value = "postgresql+psycopg://" + value[len("postgres://") :]
        elif value.startswith("postgresql://"):
            value = "postgresql+psycopg://" + value[len("postgresql://") :]
        return value

    @field_validator("celery_broker_url", "celery_result_backend", mode="before")
    @classmethod
    def _empty_string_as_none(cls, value: object) -> object:
        if isinstance(value, str) and not value.strip():
            return None
        return value

    @property
    def broker_url(self) -> str:
        """Celery broker URL, defaulting to the main Redis instance."""
        return self.celery_broker_url or self.redis_url

    @property
    def result_backend(self) -> str:
        """Celery result backend, defaulting to the main Redis instance."""
        return self.celery_result_backend or self.redis_url


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Return the process-wide settings instance.

    The cache keeps configuration consistent for the lifetime of a process.
    Tests that need different settings should call ``get_settings.cache_clear()``
    or pass a ``Settings`` instance directly to ``create_app``.
    """
    try:
        return Settings()  # type: ignore[call-arg]
    except ValidationError as exc:
        problems = []
        for error in exc.errors(include_url=False):
            field = ".".join(str(part) for part in error.get("loc", ()))
            problems.append(f"  HOCWACHT_{field.upper()}: {error['msg']}")
        message = (
            "Invalid Hocwacht configuration. Missing or invalid environment "
            "variables:\n" + "\n".join(problems)
        )
        # Do not chain the pydantic error: its context can include raw values
        # (including secrets) that should never be printed at startup.
        raise RuntimeError(message) from None
