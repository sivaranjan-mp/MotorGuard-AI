"""Environment-driven application configuration using Pydantic Settings."""

from __future__ import annotations

import json
import secrets
from functools import lru_cache
from typing import Annotated, Any

from pydantic import Field, field_validator, model_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict

from app.health_score import (
    DEFAULT_INDICATOR_WEIGHTS,
    HealthScoreConfig,
    validate_indicator_weights,
)

_EPHEMERAL_DEV_JWT_SECRET = secrets.token_urlsafe(48)


class Settings(BaseSettings):
    """Backend settings loaded from environment variables (no hardcoded secrets)."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    app_env: str = "development"
    database_url: str | None = None
    mqtt_broker_host: str = "mosquitto"
    mqtt_broker_port: int = 1883
    mqtt_backend_user: str | None = None
    mqtt_backend_password: str | None = None

    mqtt_enabled: bool = True
    mqtt_client_id: str = "motorguard-backend-ingestor"
    mqtt_keepalive_seconds: int = 30
    mqtt_reconnect_min_delay_seconds: int = 1
    mqtt_reconnect_max_delay_seconds: int = 30

    device_offline_timeout_seconds: float = 30.0
    offline_check_interval_seconds: float = 5.0

    rule_debounce_samples: int = 3
    rule_clear_debounce_samples: int = 1
    rule_temp_rise_window_seconds: float = 60.0
    rule_temp_rise_min_samples: int = 3
    rule_temp_rise_min_elapsed_seconds: float = 10.0
    rule_temp_rise_warn_c_per_min: float = 4.0
    rule_temp_rise_critical_c_per_min: float = 10.0
    rule_temp_rise_clear_c_per_min: float = 2.0

    jwt_secret_key: str | None = None
    jwt_algorithm: str = "HS256"
    jwt_access_token_expire_minutes: int = 15
    jwt_refresh_token_expire_days: int = 7

    cors_origins: Annotated[list[str], NoDecode] = Field(
        default_factory=lambda: ["http://localhost:5173", "http://127.0.0.1:5173"]
    )
    login_rate_limit_attempts: int = 5
    login_rate_limit_window_seconds: int = 60
    telemetry_default_limit: int = 100
    telemetry_max_limit: int = 1000
    sse_heartbeat_seconds: float = 15.0

    health_score_weights: dict[str, float] = Field(
        default_factory=lambda: dict(DEFAULT_INDICATOR_WEIGHTS)
    )
    health_score_min_confidence: float = 0.5
    health_score_min_history_samples: int = 5
    health_score_window_size: int = 30

    ml_anomaly_model_path: str | None = None
    ml_anomaly_metadata_path: str | None = None
    ml_anomaly_min_window_samples: int = 5
    ml_anomaly_window_size: int = 10
    ml_anomaly_debounce_samples: int = 2

    @field_validator("cors_origins", mode="before")
    @classmethod
    def _parse_cors_origins(cls, value: Any) -> list[str]:
        if value is None:
            return []
        if isinstance(value, str):
            stripped = value.strip()
            if not stripped:
                return []
            if stripped.startswith("["):
                parsed = json.loads(stripped)
                if not isinstance(parsed, list):
                    raise ValueError("CORS_ORIGINS JSON value must be a list of strings")
                return [str(item).strip() for item in parsed if str(item).strip()]
            return [part.strip() for part in stripped.split(",") if part.strip()]
        if isinstance(value, (list, tuple)):
            return [str(item).strip() for item in value if str(item).strip()]
        raise ValueError("CORS_ORIGINS must be a comma-separated string or list of origins")

    @model_validator(mode="after")
    def _validate_security_settings(self) -> Settings:
        if self.app_env.lower() == "production" and "*" in self.cors_origins:
            raise ValueError("Wildcard CORS origin '*' is not permitted in production")
        if self.jwt_access_token_expire_minutes <= 0:
            raise ValueError("jwt_access_token_expire_minutes must be > 0")
        if self.jwt_refresh_token_expire_days <= 0:
            raise ValueError("jwt_refresh_token_expire_days must be > 0")
        if self.login_rate_limit_attempts <= 0 or self.login_rate_limit_window_seconds <= 0:
            raise ValueError("login rate limit attempts and window must be > 0")
        if self.telemetry_max_limit <= 0 or self.telemetry_default_limit <= 0:
            raise ValueError("telemetry limits must be > 0")
        if self.telemetry_default_limit > self.telemetry_max_limit:
            raise ValueError("telemetry_default_limit cannot exceed telemetry_max_limit")
        validate_indicator_weights(self.health_score_weights)
        if not (0.0 <= self.health_score_min_confidence <= 1.0):
            raise ValueError("health_score_min_confidence must be in [0.0, 1.0]")
        if self.health_score_min_history_samples < 1:
            raise ValueError("health_score_min_history_samples must be >= 1")
        if self.health_score_window_size < 1:
            raise ValueError("health_score_window_size must be >= 1")
        if self.ml_anomaly_min_window_samples < 1:
            raise ValueError("ml_anomaly_min_window_samples must be >= 1")
        if self.ml_anomaly_window_size < self.ml_anomaly_min_window_samples:
            raise ValueError("ml_anomaly_window_size must be >= ml_anomaly_min_window_samples")
        if self.ml_anomaly_debounce_samples < 1:
            raise ValueError("ml_anomaly_debounce_samples must be >= 1")
        return self

    def build_health_score_config(self) -> HealthScoreConfig:
        """Build validated HealthScoreConfig from application settings."""
        return HealthScoreConfig(
            weights=self.health_score_weights,
            min_confidence=self.health_score_min_confidence,
            min_history_samples=self.health_score_min_history_samples,
        )

    def resolve_jwt_secret(self) -> str:
        """Return configured JWT signing key or ephemeral non-production key."""
        if self.jwt_secret_key and self.jwt_secret_key.strip():
            return self.jwt_secret_key.strip()
        if self.app_env.lower() == "production":
            raise RuntimeError("JWT_SECRET_KEY must be configured in production")
        return _EPHEMERAL_DEV_JWT_SECRET


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Return cached application settings instance."""
    return Settings()
