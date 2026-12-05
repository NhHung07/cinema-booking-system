from functools import lru_cache
from typing import Self

from pydantic import Field, SecretStr, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Cấu hình runtime được nạp từ biến môi trường (environment variables) hoặc file .env."""

    database_url: str = "postgresql+psycopg://postgres:postgres@localhost:5432/cinema"
    postgres_password: SecretStr | None = None
    jwt_secret_key: str = "change-me-in-development"
    require_secure_jwt: bool = False
    jwt_algorithm: str = "HS256"
    access_token_expire_minutes: int = 60
    cors_allowed_origins: str = "http://localhost:5173"
    db_pool_size: int = Field(default=5, ge=1)
    db_max_overflow: int = Field(default=10, ge=0)
    db_pool_timeout: float = Field(default=30, gt=0)
    booking_split_auth: bool = False
    seat_hold_seconds: int = Field(default=300, ge=1)
    seat_hold_max_seats: int = Field(default=6, ge=1)
    booking_max_in_flight_per_worker: int = Field(default=0, ge=0)
    catalog_cache_enabled: bool = False
    catalog_cache_namespace: str = Field(default="default", pattern=r"^[a-zA-Z0-9_-]+$")
    catalog_cache_ttl: int = Field(default=120, ge=1)
    cache_circuit_breaker_enabled: bool = True
    cache_circuit_breaker_failure_threshold: int = Field(default=5, ge=1)
    cache_circuit_breaker_recovery_seconds: float = Field(default=15.0, gt=0)
    rate_limit_enabled: bool = False
    rate_limit_window_seconds: int = Field(default=60, ge=1)
    rate_limit_auth_requests: int = Field(default=20, ge=0)
    rate_limit_booking_requests: int = Field(default=30, ge=0)
    rate_limit_read_requests: int = Field(default=120, ge=0)
    rate_limit_namespace: str = Field(default="default", pattern=r"^[a-zA-Z0-9_-]+$")
    redis_url: str = "redis://127.0.0.1:6379/0"
    redis_timeout: float = Field(default=0.1, gt=0)
    metrics_enabled: bool = False

    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", hide_input_in_errors=True)

    @model_validator(mode="after")
    def validate_signing_key(self) -> Self:
        if self.require_secure_jwt and len(self.jwt_secret_key.strip().encode("utf-8")) < 32:
            raise ValueError("JWT_SECRET_KEY must contain at least 32 bytes")
        return self

    @property
    def cors_origins(self) -> list[str]:
        """Trả về danh sách browser origin đã cấu hình dưới dạng phân cách bởi dấu phẩy."""
        return [origin.strip() for origin in self.cors_allowed_origins.split(",") if origin.strip()]


@lru_cache
def get_settings() -> Settings:
    return Settings()
