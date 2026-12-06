from __future__ import annotations

import asyncio
from pathlib import Path

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

import app.models  # noqa: F401
from app.db.base import Base
from app.models.position import Position
from app.services.sample_data import SAMPLE_POSITIONS, seed_sample_data

DATA_DIR = Path(__file__).resolve().parents[1] / "data"


@pytest.fixture()
def sample_env():
    db_file = DATA_DIR / "test_sample.db"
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


def test_repeated_seed_keeps_synced_positions(sample_env):
    """Повторный seed не должен затирать реальный портфель после синка БКС."""

    async def run():
        async with sample_env() as s:
            user = await seed_sample_data(s)
            # имитируем синк: заменяем тестовые позиции одной «реальной»
            for p in (await s.execute(select(Position).where(Position.user_id == user.id))).scalars().all():
                await s.delete(p)
            s.add(Position(
                user_id=user.id, ticker="SU26238RMFS4", isin="RU000A1038V6",
                quantity=99, average_price=500.0, current_price=502.0, currency="RUB",
            ))
            await s.commit()

            await seed_sample_data(s)
            kept = (await s.execute(select(Position).where(Position.user_id == user.id))).scalars().all()
            return kept

    kept = asyncio.run(run())
    assert len(kept) == 1
    assert kept[0].quantity == 99


def test_seed_creates_sample_portfolio(sample_env):
    async def run():
        async with sample_env() as s:
            user = await seed_sample_data(s)
            return (await s.execute(select(Position).where(Position.user_id == user.id))).scalars().all()

    positions = asyncio.run(run())
    assert len(positions) == len(SAMPLE_POSITIONS)
    assert all(p.instrument_type == "bond" for p in positions)


def test_session_token_is_long_lived(client, auth_token):
    """Локальная сессия живёт неделю, чтобы не перелогиниваться во время работы."""
    import time

    from app.core.security import decode_token

    payload = decode_token(auth_token)
    assert payload["exp"] - time.time() > 6 * 24 * 3600
