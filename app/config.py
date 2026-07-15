from functools import lru_cache
from decimal import Decimal
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    app_name: str = "Enterprise E-Commerce API"
    environment: str = "development"
    database_url: str = "sqlite:///./ecommerce_api.db"
    jwt_secret: str = "change-me-in-production"
    jwt_algorithm: str = "HS256"
    access_token_minutes: int = 30
    refresh_token_days: int = 14
    cors_origins: str = "http://localhost:3000,http://localhost:5173"
    tax_rate: Decimal = Decimal("0.05")
    free_shipping_threshold: Decimal = Decimal("2000")
    flat_shipping_fee: Decimal = Decimal("99")
    currency: str = "INR"
    redis_url: str = "redis://redis:6379/0"
    require_email_verification: bool = False
    login_max_attempts: int = 5
    login_lock_minutes: int = 15
    one_time_token_minutes: int = 30

    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    @property
    def cors_origin_list(self) -> list[str]:
        return [item.strip() for item in self.cors_origins.split(",") if item.strip()]


@lru_cache

def get_settings() -> Settings:
    return Settings()
