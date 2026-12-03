from __future__ import annotations

import json
from datetime import date, datetime, timedelta, timezone

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.security import hash_password
from app.models.bond_meta import BondMeta
from app.models.coupon_schedule import CouponSchedule
from app.models.position import Position
from app.models.user import User

DEMO_EMAIL = "demo@bks.local"
DEMO_PASSWORD = "demo12345"


async def ensure_demo_user(db: AsyncSession) -> User:
    res = await db.execute(select(User).where(User.email == DEMO_EMAIL))
    user = res.scalar_one_or_none()
    if user:
        return user
    user = User(
        email=DEMO_EMAIL,
        password_hash=hash_password(DEMO_PASSWORD),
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


async def seed_demo_data(db: AsyncSession) -> User:
    user = await ensure_demo_user(db)
    await db.execute(delete(Position).where(Position.user_id == user.id))
    # Keep bond_meta/coupon_schedule shared; upsert by isin
    today = date.today()

    bonds = [
        dict(isin="RU000A107T19", secid="SU26238RMFS4", shortname="ОФЗ 26238", emitent_title="Минфин России", emitent_inn="7710168360",
             nominal=1000, faceunit="RUB", market_price=560, aci=12.3, coupon_percent=7.1, coupon_value=35.4, coupon_period=182,
             next_coupon_date=today + timedelta(days=14), maturity_date=date(2041,5,15), offer_date=None, coupon_type="fixed", ytm=14.2, is_ofz=True, list_level=1, rating="AAA"),
        dict(isin="RU000A1068V8", secid="SU26243RMFS4", shortname="ОФЗ 26243", emitent_title="Минфин России", emitent_inn="7710168360",
             nominal=1000, faceunit="RUB", market_price=870, aci=20.1, coupon_percent=9.8, coupon_value=48.87, coupon_period=182,
             next_coupon_date=today + timedelta(days=35), maturity_date=date(2038,5,19), offer_date=None, coupon_type="fixed", ytm=13.8, is_ofz=True, list_level=1, rating="AAA"),
        dict(isin="RU000A105ZX2", secid="RU000A105ZX2", shortname="ГазпромК БО-002P", emitent_title="Газпром капитал", emitent_inn="7726588547",
             nominal=1000, faceunit="RUB", market_price=1012, aci=31.2, coupon_percent=16.5, coupon_value=41.14, coupon_period=91,
             next_coupon_date=today + timedelta(days=7), maturity_date=date(2028,2,10), offer_date=today + timedelta(days=20), coupon_type="fixed", ytm=15.9, is_ofz=False, list_level=2, rating="AA"),
        dict(isin="RU000A1079U2", secid="RU000A1079U2", shortname="СберБ БО-001P", emitent_title="Сбербанк", emitent_inn="7707083893",
             nominal=1000, faceunit="RUB", market_price=998, aci=10.5, coupon_percent=15.0, coupon_value=37.4, coupon_period=91,
             next_coupon_date=today + timedelta(days=21), maturity_date=date(2027,11,3), offer_date=None, coupon_type="floater", ytm=15.2, is_ofz=False, list_level=1, rating="AA+"),
        dict(isin="RU000A106YF0", secid="RU000A106YF0", shortname="ЛУКОЙЛ 001P-07", emitent_title="ЛУКОЙЛ", emitent_inn="7708004767",
             nominal=1000, faceunit="RUB", market_price=1005, aci=5.2, coupon_percent=14.8, coupon_value=36.9, coupon_period=91,
             next_coupon_date=today + timedelta(days=49), maturity_date=date(2029,6,20), offer_date=None, coupon_type="fixed", ytm=14.7, is_ofz=False, list_level=1, rating="AAA"),
    ]

    for b in bonds:
        res = await db.execute(select(BondMeta).where(BondMeta.isin == b["isin"]))
        row = res.scalar_one_or_none()
        if not row:
            row = BondMeta(isin=b["isin"])
            db.add(row)
        for k, v in b.items():
            setattr(row, k, v)
        row.updated_at = datetime.now(timezone.utc)

    await db.flush()

    positions = [
        Position(user_id=user.id, account="DEMO", ticker="SU26238RMFS4", isin="RU000A107T19", class_code="TQCB", exchange="MOEX", instrument_type="bond", quantity=20, average_price=540, current_price=560, currency="RUB"),
        Position(user_id=user.id, account="DEMO", ticker="SU26243RMFS4", isin="RU000A1068V8", class_code="TQCB", exchange="MOEX", instrument_type="bond", quantity=10, average_price=850, current_price=870, currency="RUB"),
        Position(user_id=user.id, account="DEMO", ticker="RU000A105ZX2", isin="RU000A105ZX2", class_code="TQCB", exchange="MOEX", instrument_type="bond", quantity=15, average_price=1000, current_price=1012, currency="RUB"),
        Position(user_id=user.id, account="DEMO", ticker="RU000A1079U2", isin="RU000A1079U2", class_code="TQCB", exchange="MOEX", instrument_type="bond", quantity=12, average_price=990, current_price=998, currency="RUB"),
        Position(user_id=user.id, account="DEMO", ticker="RU000A106YF0", isin="RU000A106YF0", class_code="TQCB", exchange="MOEX", instrument_type="bond", quantity=8, average_price=995, current_price=1005, currency="RUB"),
    ]
    db.add_all(positions)

    # Seed coupon schedule for next ~26 weeks to visualize calendar
    await db.execute(delete(CouponSchedule).where(CouponSchedule.isin.in_([b["isin"] for b in bonds])))
    for b in bonds:
        period = b["coupon_period"] or 91
        value = b["coupon_value"] or 0
        d = b["next_coupon_date"]
        for _ in range(8):
            db.add(CouponSchedule(isin=b["isin"], coupon_date=d, record_date=d - timedelta(days=1), value=value, value_rub=value, faceunit="RUB"))
            d = d + timedelta(days=period)

    await db.commit()
    return user
