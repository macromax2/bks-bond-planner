"""Тестовый портфель и справочники для pytest.

В рабочем приложении не используется: `main.lifespan` вызывает seed только при
APP_ENV=testing. Данные — реальные ISIN/тикеры MOEX, чтобы проверять обогащение,
купонный календарь и советник без сети.
"""
from __future__ import annotations

import json
from datetime import date, datetime, timedelta, timezone

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.security import hash_password
from app.models.bond_meta import BondMeta
from app.models.coupon_schedule import CouponSchedule
from app.models.position import Position
from app.models.user import User

SAMPLE_EMAIL = "owner@example.com"
SAMPLE_PASSWORD = "local-owner"

SAMPLE_BONDS = [
    dict(
        isin="RU000A1038V6", secid="SU26238RMFS4", shortname="ОФЗ 26238",
        emitent_title="Минфин России", emitent_inn="7710168360",
        nominal=1000, faceunit="RUB", market_price=503.17, aci=9.7, coupon_percent=7.1,
        coupon_value=35.4, coupon_period=182, next_coupon_date=date(2027, 6, 2),
        maturity_date=date(2041, 5, 15), offer_date=None, coupon_type="fixed",
        ytm=16.5, is_ofz=True, list_level=1, rating="AAA",
    ),
    dict(
        isin="RU000A106E90", secid="SU26243RMFS4", shortname="ОФЗ 26243",
        emitent_title="Минфин России", emitent_inn="7710168360",
        nominal=1000, faceunit="RUB", market_price=854.0, aci=14.3, coupon_percent=9.8,
        coupon_value=48.87, coupon_period=182, next_coupon_date=date(2027, 5, 19),
        maturity_date=date(2038, 5, 19), offer_date=None, coupon_type="fixed",
        ytm=14.2, is_ofz=True, list_level=1, rating="AAA",
    ),
    dict(
        isin="RU000A106AT1", secid="RU000A106AT1", shortname="ГазпромКP6",
        emitent_title="Газпром капитал", emitent_inn="7726588547",
        nominal=1000, faceunit="RUB", market_price=1012.0, aci=31.2, coupon_percent=16.5,
        coupon_value=41.14, coupon_period=91, next_coupon_date=date(2027, 2, 10),
        maturity_date=date(2028, 2, 10), offer_date=date(2026, 12, 24), coupon_type="fixed",
        ytm=15.9, is_ofz=False, list_level=2, rating="AA",
    ),
    dict(
        isin="RU000A10DS74", secid="RU000A10DS74", shortname="Сбер Sb51R",
        emitent_title="Сбербанк", emitent_inn="7707083893",
        nominal=1000, faceunit="RUB", market_price=998.0, aci=10.5, coupon_percent=15.0,
        coupon_value=37.4, coupon_period=91, next_coupon_date=date(2027, 3, 3),
        maturity_date=date(2027, 11, 3), offer_date=None, coupon_type="floater",
        ytm=15.2, is_ofz=False, list_level=1, rating="AA+",
    ),
    dict(
        isin="RU000A1059Q2", secid="RU000A1059Q2", shortname="ЛУКОЙЛ 30",
        emitent_title="ЛУКОЙЛ", emitent_inn="7708004767",
        nominal=1000, faceunit="RUB", market_price=1005.0, aci=5.2, coupon_percent=14.8,
        coupon_value=36.9, coupon_period=91, next_coupon_date=date(2027, 3, 21),
        maturity_date=date(2029, 6, 20), offer_date=None, coupon_type="fixed",
        ytm=14.7, is_ofz=False, list_level=3, rating="AAA",
    ),
]

SAMPLE_POSITIONS = [
    dict(ticker="SU26238RMFS4", isin="RU000A1038V6", quantity=20, average_price=480.0),
    dict(ticker="SU26243RMFS4", isin="RU000A106E90", quantity=10, average_price=830.0),
    dict(ticker="RU000A106AT1", isin="RU000A106AT1", quantity=15, average_price=1000.0),
    dict(ticker="RU000A10DS74", isin="RU000A10DS74", quantity=12, average_price=990.0),
    dict(ticker="RU000A1059Q2", isin="RU000A1059Q2", quantity=8, average_price=995.0),
]


async def ensure_sample_user(db: AsyncSession) -> User:
    res = await db.execute(select(User).where(User.email == SAMPLE_EMAIL))
    user = res.scalar_one_or_none()
    if user:
        return user
    user = User(
        email=SAMPLE_EMAIL,
        password_hash=hash_password(SAMPLE_PASSWORD),
        is_active=True,
        strategy_settings_json=json.dumps({
            "target_monthly_coupon": 50000,
            "monthly_topup": 15000,
            "reinvest_coupons": True,
            "max_issuer_share": 0.10,
            "target_ofz_share": 0.60,
            "target_floater_share": 0.30,
            "ladder_target_qty": 50,
        }),
    )
    db.add(user)
    await db.commit()
    await db.refresh(user)
    return user


async def seed_sample_data(db: AsyncSession) -> User:
    """Создать тестовый портфель, если позиций ещё нет.

    Существующие строки bonds_meta/coupon_schedule не перетираем — там могут
    лежать свежие MOEX-данные. Позиции не трогаем, если они уже есть.
    """
    user = await ensure_sample_user(db)
    has_positions = (
        await db.execute(select(Position.id).where(Position.user_id == user.id).limit(1))
    ).first() is not None

    rows_by_isin: dict[str, BondMeta] = {}
    for b in SAMPLE_BONDS:
        res = await db.execute(select(BondMeta).where(BondMeta.isin == b["isin"]))
        row = res.scalar_one_or_none()
        if row:
            row.emitent_title = b["emitent_title"]
            row.emitent_inn = b["emitent_inn"]
            row.secid = b["secid"]
            row.is_ofz = b["is_ofz"]
            rows_by_isin[b["isin"]] = row
            continue
        row = BondMeta(isin=b["isin"])
        for k, v in b.items():
            setattr(row, k, v)
        row.updated_at = datetime.now(timezone.utc)
        db.add(row)
        rows_by_isin[b["isin"]] = row
        period = b["coupon_period"] or 91
        value = b["coupon_value"] or 0
        d = b["next_coupon_date"]
        for _ in range(8):
            db.add(CouponSchedule(
                isin=b["isin"], coupon_date=d, record_date=d - timedelta(days=1),
                value=value, value_rub=value, faceunit="RUB",
            ))
            d = d + timedelta(days=period)

    await db.flush()

    if not has_positions:
        for p in SAMPLE_POSITIONS:
            row = rows_by_isin.get(p["isin"])
            current = (row.market_price if row and row.market_price else None) or p["average_price"] * 1.02
            aci = row.aci if row else 0.0
            qty = p["quantity"]
            db.add(Position(
                user_id=user.id, account="SAMPLE", ticker=p["ticker"], isin=p["isin"],
                class_code="TQCB", exchange="MOEX", instrument_type="bond",
                name=row.shortname if row else p["ticker"],
                quantity=qty, average_price=p["average_price"],
                current_price=round(current, 2), accrued_income=aci,
                current_value=round((current + (aci or 0)) * qty, 2),
                currency="RUB",
            ))

    await db.commit()
    return user


__all__ = [
    "SAMPLE_BONDS",
    "SAMPLE_EMAIL",
    "SAMPLE_PASSWORD",
    "SAMPLE_POSITIONS",
    "ensure_sample_user",
    "seed_sample_data",
]
