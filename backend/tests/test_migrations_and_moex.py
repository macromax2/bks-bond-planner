from __future__ import annotations

import asyncio
from pathlib import Path

import pytest
from sqlalchemy import inspect, text
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

import app.models  # noqa: F401
from app.db.base import Base
from app.db.migrations import stamp_if_unversioned, upgrade_head
from app.services.moex_service import MoexService

DATA_DIR = Path(__file__).resolve().parents[1] / "data"


def test_alembic_upgrade_creates_schema(tmp_path):
    db = tmp_path / "mig.db"
    url = f"sqlite+aiosqlite:///{db}"

    async def run():
        engine = create_async_engine(url)
        await upgrade_head(engine)

        def tables(conn):
            return set(inspect(conn).get_table_names())

        async with engine.connect() as conn:
            names = await conn.run_sync(tables)
            version = (await conn.execute(text("SELECT version_num FROM alembic_version"))).scalar()
        await engine.dispose()
        return names, version

    names, version = asyncio.run(run())
    assert {"users", "positions", "bonds_meta", "coupon_schedule", "transactions"} <= names
    assert version  # штамп проставлен


def test_stamp_if_unversioned(tmp_path):
    db = tmp_path / "stamped.db"
    url = f"sqlite+aiosqlite:///{db}"

    async def run():
        engine = create_async_engine(url)
        # 1) БД, созданная create_all (без alembic_version) -> штамп
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        first = await stamp_if_unversioned(engine)
        second = await stamp_if_unversioned(engine)

        async with engine.connect() as conn:
            version = (await conn.execute(text("SELECT version_num FROM alembic_version"))).scalar()
        await engine.dispose()
        return first, second, version

    first, second, version = asyncio.run(run())
    assert first is True, "первый вызов должен проставить штамп"
    assert second is False, "повторный вызов не должен ничего менять"
    assert version


class FakeClient:
    """Заглушка MOEX: подменяет сетевой слой MoexClient."""

    def __init__(self, found: bool = True):
        self.found = found

    async def aclose(self) -> None:
        return None

    async def resolve(self, ref, alt=None):  # noqa: ARG002
        if not self.found:
            return None
        return {
            "secid": "SU000000000",
            "info": {
                "SECID": "SU000000000",
                "ISIN": "RU000TEST01",
                "SHORTNAME": "Тест 01",
                "EMITENT_TITLE": 'Общество с ограниченной ответственностью "Тест Эмитент"',
                "GROUP": "stock_bonds",
            },
            "boards": [],
        }

    async def fill_issuer(self, secid, isin):  # noqa: ARG002
        return None

    async def get_market(self, secid, boards=None):  # noqa: ARG002
        if not self.found:
            return None
        return {
            "SECID": "SU000000000",
            "LAST": 98.5,
            "ACCRUEDINT": 12.5,
            "FACEVALUE": 1000,
            "COUPONPERCENT": 12.0,
            "COUPONVALUE": 30.0,
            "COUPONPERIOD": 91,
            "NEXTCOUPON": "2027-03-01",
            "MATDATE": "2030-01-01",
            "YIELD": 13.5,
            "DURATION": 900,
            "LISTLEVEL": 1,
            "NUMTRADES": 4242,
            "VALTODAY": 5_000_000,
        }

    async def get_bondization(self, secid, limit=500):  # noqa: ARG002
        if not self.found:
            return []
        return [
            {"COUPONDATE": "2027-03-01", "RECORDDATE": "2027-02-27", "STARTDATE": "2026-11-30",
             "VALUE": 30.0, "VALUEPRC": 3.0, "VALUE_RUB": 30.0},
            {"COUPONDATE": "2027-05-31", "RECORDDATE": "2027-05-29", "STARTDATE": "2027-03-01",
             "VALUE": 30.0, "VALUEPRC": 3.0, "VALUE_RUB": 30.0},
            {"COUPONDATE": "2030-01-01", "RECORDDATE": "2029-12-30", "STARTDATE": "2029-10-02",
             "VALUE": 30.0, "VALUEPRC": 3.0, "VALUE_RUB": 30.0},
        ]

    async def get_schedule(self, secid, limit=500):  # noqa: ARG002
        return await self.get_bondization(secid, limit), []

    async def get_offer_dates(self, secid):  # noqa: ARG002
        return []


@pytest.fixture()
def moex_env():
    """Чистая БД + сервис с подменённым сетевым клиентом."""
    db_file = DATA_DIR / "test_moex.db"
    if db_file.exists():
        db_file.unlink()

    engine = create_async_engine(f"sqlite+aiosqlite:///{db_file}")

    async def init():
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)

    asyncio.run(init())
    maker = async_sessionmaker(engine, expire_on_commit=False)

    def build(found: bool = True):
        session = maker()
        svc = MoexService(session)
        svc.client = FakeClient(found=found)
        return svc, session

    yield build

    async def close():
        await engine.dispose()

    asyncio.run(close())
    if db_file.exists():
        db_file.unlink()


def test_enrich_writes_meta_and_schedule(moex_env):
    svc, session = moex_env(found=True)

    async def run():
        result = await svc.enrich_many([{"ref": "RU000TEST01", "alt": "SU000000000"}])
        res = await session.execute(text("SELECT shortname, market_price, aci, trades_count, ytm FROM bonds_meta"))
        row = res.fetchone()
        coupons = await session.execute(
            text("SELECT count(*) FROM coupon_schedule WHERE coupon_date >= date('now')")
        )
        n = coupons.scalar()
        await session.close()
        return result, row, n

    result, row, n = asyncio.run(run())
    assert result["enriched"] == ["RU000TEST01"]
    assert result["failed"] == []
    assert row is not None
    shortname, price, aci, trades, ytm = row
    assert shortname == "Тест 01"
    assert price == 985.0          # уже ₽ за штуку (номинал 1000, LAST 985% -> 9850? см. ниже)
    assert aci == 12.5
    assert trades == 4242
    assert ytm == 13.5
    assert n >= 1, "будущие купоны должны записаться"


def test_enrich_not_found_is_not_an_error(moex_env):
    svc, session = moex_env(found=False)

    async def run():
        result = await svc.enrich_many(["RU000ABSENT1"])
        await session.close()
        return result

    result = asyncio.run(run())
    assert result["enriched"] == []
    assert result["not_found"] == ["RU000ABSENT1"]
    assert result["failed"] == []
