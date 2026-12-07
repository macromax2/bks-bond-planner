from __future__ import annotations

from pathlib import Path
from urllib.parse import parse_qs, urlencode, urlsplit, urlunsplit

from pydantic import field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=("../.env", ".env"), env_file_encoding="utf-8", extra="ignore")

    app_name: str = "BKS Bond Planner"
    app_env: str = "development"
    secret_key: str = "change-me-in-prod"
    encryption_key: str = ""  # base64 urlsafe 32-byte key for Fernet; generated fallback in dev
    algorithm: str = "HS256"
    access_token_expire_minutes: int = 10080  # 7 дней: личный кабинет, чтобы не перелогиниваться
    refresh_token_expire_days: int = 30

    database_url: str = "sqlite+aiosqlite:///./data/app.db"

    bks_auth_url: str = "https://be.broker.ru/trade-api-keycloak/realms/tradeapi/protocol/openid-connect/token"
    bks_portfolio_url: str = "https://be.broker.ru/trade-api-bff-portfolio/api/v1/portfolio"
    bks_limits_url: str = "https://be.broker.ru/trade-api-bff-limit/api/v1/limits"
    bks_operations_url: str = "https://be.broker.ru/trade-api-bff-nontrade-operations/api/v1/operations/search"
    bks_trades_url: str = "https://be.broker.ru/trade-api-bff-trade-details/api/v1/trades/search"

    moex_base_url: str = "https://iss.moex.com/iss"
    moex_cache_ttl_seconds: int = 3600

    enable_scheduler: bool = True
    cors_origins: list[str] = [
        "http://localhost:5173",
        "http://127.0.0.1:5173",
        # статическая страница GitHub Pages (режим ?api=http://<адрес>:8010)
        "https://macromax2.github.io",
    ]

    @field_validator("database_url")
    @classmethod
    def _normalize_database_url(cls, v: str) -> str:
        """Принимаем строку из панели Neon/Render как есть.

        Neon выдаёт `postgresql://...?sslmode=require`; SQLAlchemy ждёт драйвер
        asyncpg и параметр `ssl`. Иначе приложение не стартует на хостинге.
        """
        for prefix in ("postgres://", "postgresql://"):
            if v.startswith(prefix):
                v = "postgresql+asyncpg://" + v[len(prefix):]
                break
        if v.startswith("postgresql+asyncpg://"):
            parts = urlsplit(v)
            params = [
                ("ssl" if key == "sslmode" else key, value)
                for key, values in parse_qs(parts.query).items()
                if key != "channel_binding"  # Neon добавляет его, asyncpg не понимает
                for value in values
            ]
            v = urlunsplit(parts._replace(query=urlencode(params)))
        return v

    @property
    def data_dir(self) -> Path:
        p = Path(__file__).resolve().parents[2] / "data"
        p.mkdir(parents=True, exist_ok=True)
        return p


settings = Settings()
