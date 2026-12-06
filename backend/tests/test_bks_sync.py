from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

import app.models  # noqa: F401
from app.db.base import Base
from app.models.position import Position
from app.models.transaction import Transaction
from app.models.user import User
from app.services.bks_service import (
    BksService,
    _kind_from_operation,
    _pick,
    _rows,
    _to_dt,
    _to_float,
)

DATA_DIR = Path(__file__).resolve().parents[1] / "data"


class FakeBksClient:
    """Заглушка BKS Trade API: те же методы, что у BksClient, без сети."""

    def __init__(self) -> None:
        self.calls: list[str] = []

    async def exchange_refresh_token(self, refresh_token: str) -> dict:
        self.calls.append("auth")
        assert refresh_token
        return {"access_token": "access-1", "refresh_token": "refresh-2", "expires_in": 86400}

    async def get_portfolio(self, access_token: str) -> list[dict]:
        self.calls.append("portfolio")
        return [
            {
                "ticker": "SU26238RMFS4",
                "isin": "RU000A1038V6",
                "quantity": 10,
                "averagePrice": 480.0,
                "currentPrice": 502.5,
                "currency": "RUB",
                "account": "ACC-1",
            }
        ]

    async def get_limits(self, access_token: str) -> dict:
        self.calls.append("limits")
        return {"cash": 1234.5}

    async def search_trades(self, access_token: str, body: dict, page: int = 0, size: int = 50) -> dict:
        self.calls.append("trades")
        return {
            "items": [
                {
                    "tradeNum": "T-1",
                    "ticker": "SU26238RMFS4",
                    "isin": "RU000A1038V6",
                    "tradeDate": "2026-11-20T10:15:00",
                    "quantity": 5,
                    "price": 500.0,
                    "amount": 2500.0,
                    "side": "BUY",
                    "currency": "RUB",
                }
            ]
        }

    async def search_operations(self, access_token: str, body: dict, page: int = 0, size: int = 50) -> dict:
        self.calls.append("operations")
        return {
            "items": [
                {
                    "id": "OP-1",
                    "operationType": "COUPON",
                    "ticker": "SU26238RMFS4",
                    "isin": "RU000A1038V6",
                    "date": "2026-12-01",
                    "amount": 35.4,
                    "currency": "RUB",
                    "quantity": 10,
                },
                {"id": "OP-2", "operationType": "DIVIDEND", "ticker": "SBER", "date": "2026-12-02", "amount": 100.0},
                # биржевую сделку операции не должны дублировать — её пишут trades
                {"id": "OP-3", "operationType": "BUY", "ticker": "SU26238RMFS4", "date": "2026-12-03", "amount": -5000.0},
            ]
        }

    @staticmethod
    def access_expiry(expires_in: int | None):
        if not expires_in:
            return None
        return datetime.now(timezone.utc) + timedelta(seconds=int(expires_in))


@pytest.fixture()
def bks_env():
    db_file = DATA_DIR / "test_bks.db"
    if db_file.exists():
        db_file.unlink()
    engine = create_async_engine(f"sqlite+aiosqlite:///{db_file}")

    async def init():
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        maker = async_sessionmaker(engine, expire_on_commit=False)
        async with maker() as s:
            s.add(User(email="bks@test.local", password_hash="x"))
            await s.commit()
        return maker

    maker = asyncio.run(init())
    yield maker
    asyncio.run(engine.dispose())
    if db_file.exists():
        db_file.unlink()


async def _user(session) -> User:
    return (await session.execute(select(User).where(User.email == "bks@test.local"))).scalar_one()


def test_connect_encrypts_tokens(bks_env):
    async def run():
        async with bks_env() as s:
            user = await _user(s)
            svc = BksService(s)
            svc.client = FakeBksClient()
            await svc.connect(user, "refresh-1")
            return (
                user.bks_refresh_token_encrypted,
                user.bks_access_token_encrypted,
                user.bks_access_token_expires_at,
            )

    refresh_enc, access_enc, expires = asyncio.run(run())
    assert refresh_enc and "refresh-1" not in refresh_enc
    assert access_enc and "access-1" not in access_enc
    assert expires is not None


def test_sync_all_maps_positions_and_transactions(bks_env):
    async def run():
        async with bks_env() as s:
            user = await _user(s)
            fake = FakeBksClient()
            svc = BksService(s)
            svc.client = fake
            await svc.connect(user, "refresh-1")
            first = await svc.sync_all(user, days=365)

            positions = (await s.execute(select(Position).where(Position.user_id == user.id))).scalars().all()
            txs = (await s.execute(select(Transaction).where(Transaction.user_id == user.id))).scalars().all()

            second = await svc.sync_all(user, days=365)
            txs_after = (await s.execute(select(Transaction).where(Transaction.user_id == user.id))).scalars().all()
            return first, second, positions, txs, txs_after

    first, second, positions, txs, txs_after = asyncio.run(run())

    assert first["positions"] == 1
    assert first["trades"] == {"created": 1, "skipped": 0, "total": 1}
    # COUPON + DIVIDEND, а BUY отфильтрован
    assert first["operations"] == {"created": 2, "skipped": 0, "total": 3}

    assert len(positions) == 1
    p = positions[0]
    assert p.ticker == "SU26238RMFS4"
    assert p.isin == "RU000A1038V6"
    assert p.quantity == 10
    assert p.current_price == 502.5

    kinds = sorted(t.kind for t in txs)
    assert kinds == ["coupon", "dividend", "trade"]
    # повторный синк идемпотентен
    assert second["trades"]["skipped"] == 1
    assert second["operations"]["skipped"] == 2
    assert len(txs_after) == len(txs)


def test_sync_requires_connected_token(bks_env):
    async def run():
        async with bks_env() as s:
            user = await _user(s)
            svc = BksService(s)
            svc.client = FakeBksClient()
            try:
                await svc.sync_all(user)
            except ValueError as e:
                return str(e)
            return None

    err = asyncio.run(run())
    assert err and "token" in err.lower()


def test_rows_extracts_nested_lists():
    assert _rows({"data": {"items": [{"a": 1}]}}) == [{"a": 1}]
    assert _rows({"page": {"content": [{"b": 2}]}}) == [{"b": 2}]
    assert _rows([{"c": 3}, "junk"]) == [{"c": 3}]
    assert _rows({"unknown": []}) == []


def test_pick_and_float_are_tolerant():
    assert _pick({"Ticker": "SBER"}, "ticker") == "SBER"
    assert _pick({"ticker": None, "security": "GAZP"}, "ticker", "security") == "GAZP"
    assert _pick({"a": "", "b": 0}, "a", "b") == 0
    assert _to_float("1 234,56") == 1234.56
    assert _to_float("") is None
    assert _to_float("n/a") is None


def test_datetime_formats():
    assert _to_dt("2026-12-01").year == 2026
    assert _to_dt("01.12.2026 10:30:00").month == 12
    assert _to_dt("2026-12-01T10:30:00+03:00").tzinfo is not None
    assert _to_dt("not a date") is None


def test_operation_kinds():
    assert _kind_from_operation("COUPON") == "coupon"
    assert _kind_from_operation("Выплата купона") == "coupon"
    assert _kind_from_operation("DIVIDEND") == "dividend"
    assert _kind_from_operation("PARTIAL_REPAYMENT") == "amortization"
    assert _kind_from_operation("REPAYMENT") == "amortization"
    assert _kind_from_operation("BUY") == "trade"
    assert _kind_from_operation("SOMETHING") == "other"


def _fake_jwt(payload: dict) -> str:
    import base64
    import json

    def enc(obj: dict) -> str:
        return base64.urlsafe_b64encode(json.dumps(obj).encode()).decode().rstrip("=")

    return f"{enc({'alg': 'none', 'typ': 'JWT'})}.{enc(payload)}.signature"


def test_token_hint_expired():
    import time

    from app.services.bks_service import token_hint

    hint = token_hint(_fake_jwt({"exp": int(time.time()) - 3600, "typ": "Refresh"}))
    assert "истёк" in hint


def test_token_hint_wrong_type_and_client():
    import time

    from app.services.bks_service import token_hint

    assert "access" in token_hint(_fake_jwt({"exp": int(time.time()) + 86400, "typ": "Bearer"}))
    assert "client_id=other-app" in token_hint(
        _fake_jwt({"exp": int(time.time()) + 86400, "typ": "Refresh", "azp": "other-app"})
    )
    assert "корректный" in token_hint(_fake_jwt({"exp": int(time.time()) + 86400, "typ": "Refresh"}))
    assert "не похоже" in token_hint("not-a-jwt")


def test_error_detail_parses_keycloak_body():
    from app.integrations.bks_client import _error_detail

    class Resp:
        status_code = 400
        text = "<html>bad request</html>"

        def json(self):
            return {"error": "invalid_grant", "error_description": "Invalid refresh token"}

    assert _error_detail(Resp()) == "Invalid refresh token"

    class PlainResp:
        status_code = 500
        text = "oops"

        def json(self):
            raise ValueError("not json")

    assert _error_detail(PlainResp()) == "oops"


def test_sync_uses_bks_datetime_format(bks_env):
    """BKS требует yyyy-MM-dd'T'HH:mm:ss.SSSX для startDateTime/endDateTime (иначе 422)."""
    import re

    captured: list[dict] = []

    class Capturing(FakeBksClient):
        async def search_trades(self, access_token, body, page=0, size=50):
            captured.append(dict(body))
            return await super().search_trades(access_token, body, page, size)

        async def search_operations(self, access_token, body, page=0, size=50):
            captured.append(dict(body))
            return await super().search_operations(access_token, body, page, size)

    async def run():
        async with bks_env() as s:
            user = await _user(s)
            svc = BksService(s)
            svc.client = Capturing()
            await svc.connect(user, "refresh-1")
            await svc.sync_all(user, days=30)

    asyncio.run(run())
    assert len(captured) == 2
    pattern = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\.\d{3}Z$")
    for body in captured:
        assert pattern.match(body["startDateTime"]), body["startDateTime"]
        assert pattern.match(body["endDateTime"]), body["endDateTime"]


def test_positions_get_isin_fallback_for_bonds(bks_env):
    """Если BKS не отдал ISIN, у облигаций в positions.isin попадает тикер (ключ обогащения)."""

    class NoIsinClient(FakeBksClient):
        async def get_portfolio(self, access_token):
            return [
                {"ticker": "RU000A10C8C0", "quantity": 3, "instrumentType": "BONDS"},
                {"ticker": "GAZP", "quantity": 10, "instrumentType": "STOCK"},
                {"ticker": "SU26238RMFS4", "isin": "RU000A1038V6", "quantity": 2, "instrumentType": "BONDS"},
            ]

    async def run():
        async with bks_env() as s:
            user = await _user(s)
            svc = BksService(s)
            svc.client = NoIsinClient()
            await svc.connect(user, "refresh-1")
            await svc.sync_portfolio(user)
            rows = (await s.execute(select(Position).where(Position.user_id == user.id))).scalars().all()
            return {p.ticker: p.isin for p in rows}

    by_ticker = asyncio.run(run())
    assert by_ticker["RU000A10C8C0"] == "RU000A10C8C0"  # фолбэк тикером
    assert by_ticker["GAZP"] is None  # не облигация — не подменяем
    assert by_ticker["SU26238RMFS4"] == "RU000A1038V6"  # ISIN от BKS приоритетнее
