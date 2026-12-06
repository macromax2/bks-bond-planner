from __future__ import annotations

import asyncio
from pathlib import Path

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

import app.models  # noqa: F401
from app.db.base import Base
from app.models.position import Position
from app.services.demo_service import DEMO_POSITIONS, seed_demo_data

DATA_DIR = Path(__file__).resolve().parents[1] / "data"


@pytest.fixture()
def demo_env():
    db_file = DATA_DIR / "test_demo.db"
    if db_file.exists():
        db_file.unlink()
    engine = create_async_engine(f"sqlite+aiosqlite:///{db_file}")

    async def init():
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        return async_sessionmaker(engine, expire_on_commit=False)

    maker = asyncio.run(init())
    yield maker
    asyncio.run(engine.dispose())
    if db_file.exists():
        db_file.unlink()


def test_repeated_seed_keeps_synced_positions(demo_env):
    """Повторный демо-вход не должен затирать реальный портфель после синка БКС."""

    async def run():
        async with demo_env() as s:
            user = await seed_demo_data(s)
            # имитируем синк: заменяем демо-позиции одной «реальной»
            for p in (await s.execute(select(Position).where(Position.user_id == user.id))).scalars().all():
                await s.delete(p)
            s.add(Position(
                user_id=user.id, ticker="SU26238RMFS4", isin="RU000A1038V6",
                quantity=99, average_price=500.0, current_price=502.0, currency="RUB",
            ))
            await s.commit()

            # обычный демо-вход: позиции не трогаем
            await seed_demo_data(s)
            kept = (await s.execute(select(Position).where(Position.user_id == user.id))).scalars().all()

            # явный сброс: возвращается демо-набор
            await seed_demo_data(s, reset_positions=True)
            reset = (await s.execute(select(Position).where(Position.user_id == user.id))).scalars().all()
            return kept, reset

    kept, reset = asyncio.run(run())
    assert len(kept) == 1
    assert kept[0].quantity == 99
    assert len(reset) == len(DEMO_POSITIONS)


def test_demo_login_token_is_long_lived(client, demo_token):
    """Демо-токен живёт неделю, чтобы сессия не отваливалась во время работы."""
    import time

    from app.core.security import decode_token

    payload = decode_token(demo_token)
    assert payload["exp"] - time.time() > 6 * 24 * 3600
