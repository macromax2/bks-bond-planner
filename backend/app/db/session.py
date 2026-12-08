from __future__ import annotations

from collections.abc import AsyncGenerator

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from app.core.config import settings

# Serverless (Vercel) + Neon: пул соединений между вызовами не живёт,
# поэтому для Postgres открываем соединение на запрос.
_engine_kwargs: dict = {"echo": False, "future": True}
if settings.database_url.startswith("postgresql"):
    _engine_kwargs["poolclass"] = NullPool
    # Инстанс может быть убит по таймауту: не даём «мёртвой» транзакции
    # держать блокировки таблиц дольше 15 секунд.
    _engine_kwargs["connect_args"] = {
        # ждём «спящий» Neon не дольше 20 с, дальше — честная ошибка
        "timeout": 20,
        "server_settings": {"idle_in_transaction_session_timeout": "15000"},
    }

engine = create_async_engine(settings.database_url, **_engine_kwargs)
SessionLocal = async_sessionmaker(engine, expire_on_commit=False, class_=AsyncSession)


async def get_db() -> AsyncGenerator[AsyncSession, None]:
    async with SessionLocal() as session:
        yield session
