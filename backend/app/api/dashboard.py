from __future__ import annotations

from collections import defaultdict
from datetime import date, timedelta

from fastapi import APIRouter, Depends
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_user
from app.db.session import get_db
from app.models.bond_meta import BondMeta
from app.models.coupon_schedule import CouponSchedule
from app.models.position import Position
from app.models.user import User

router = APIRouter(prefix="/dashboard", tags=["dashboard"])


@router.get("/summary")
async def summary(db: AsyncSession = Depends(get_db), user: User = Depends(get_current_user)):
    import json
    settings = {"max_issuer_share": 0.10}
    if user.strategy_settings_json:
        try:
            settings.update(json.loads(user.strategy_settings_json))
        except Exception:
            pass
    max_issuer_share = float(settings.get("max_issuer_share", 0.10) or 0.10)

    pos_res = await db.execute(select(Position).where(Position.user_id == user.id))
    positions = pos_res.scalars().all()
    isins = [p.isin for p in positions if p.isin]
    meta_res = await db.execute(select(BondMeta).where(BondMeta.isin.in_(isins))) if isins else None
    metas = {m.isin: m for m in (meta_res.scalars().all() if meta_res else [])}

    total_value = 0.0
    annual_coupon = 0.0
    weighted_ytm_num = 0.0
    weighted_ytm_den = 0.0
    by_issuer = defaultdict(lambda: {"value": 0.0, "bonds": [], "is_ofz": False})
    ofz_value = 0.0
    corp_value = 0.0
    fixed_value = 0.0
    floater_value = 0.0

    for p in positions:
        m = metas.get(p.isin or "")
        price = p.current_price or (m.market_price if m else None) or p.average_price or 0
        aci = float(m.aci) if (m and m.aci is not None) else 0.0
        value = (price + aci) * p.quantity
        total_value += value
        issuer = (m.emitent_title if m else None) or "Неизвестно"
        is_ofz = bool(m.is_ofz) if m else False
        bond = {
            "ticker": m.secid if m else p.ticker,
            "isin": p.isin,
            "name": m.shortname if m else p.ticker,
            "quantity": p.quantity,
            "average_price": p.average_price,
            "current_price": price,
            "aci": round(aci, 4),
            "coupon_value": m.coupon_value if m else None,
            "coupon_period": m.coupon_period if m else None,
            "next_coupon_date": m.next_coupon_date.isoformat() if (m and m.next_coupon_date) else None,
            "maturity_date": m.maturity_date.isoformat() if (m and m.maturity_date) else None,
            "offer_date": m.offer_date.isoformat() if (m and m.offer_date) else None,
            "ytm": m.ytm if m else None,
            "value": round(value, 2),
            "currency": p.currency or "RUB",
            "is_ofz": is_ofz,
        }
        by_issuer[issuer]["value"] += value
        by_issuer[issuer]["bonds"].append(bond)
        by_issuer[issuer]["is_ofz"] = by_issuer[issuer]["is_ofz"] or is_ofz
        if m:
            coupon_value = m.coupon_value or 0
            period = m.coupon_period or 0
            if coupon_value and period:
                annual_coupon += (365 / period) * coupon_value * p.quantity
            if m.ytm:
                weighted_ytm_num += m.ytm * value
                weighted_ytm_den += value
            if is_ofz:
                ofz_value += value
            else:
                corp_value += value
            if (m.coupon_type or "fixed") == "floater":
                floater_value += value
            else:
                fixed_value += value

    nearest = None
    if isins:
        today = date.today()
        cs_res = await db.execute(
            select(CouponSchedule, BondMeta)
            .join(BondMeta, BondMeta.isin == CouponSchedule.isin)
            .where(CouponSchedule.isin.in_(isins), CouponSchedule.coupon_date >= today)
            .order_by(CouponSchedule.coupon_date.asc())
        )
        for cs, m in cs_res.all():
            qty = sum(p.quantity for p in positions if p.isin == cs.isin)
            amount = (cs.value_rub or cs.value or 0) * qty
            nearest = {
                "date": cs.coupon_date.isoformat(),
                "amount": round(amount, 2),
                "ticker": m.secid or m.isin,
                "name": m.shortname,
            }
            break

    issuers = []
    blocked_issuers = []
    for name, data in sorted(by_issuer.items(), key=lambda x: x[1]["value"], reverse=True):
        val = data["value"]
        share = (val / total_value) if total_value else 0
        is_ofz_issuer = bool(data["is_ofz"]) or name == "Минфин России"
        alert = share > max_issuer_share and not is_ofz_issuer
        # одна бумага может лежать на нескольких счетах — для витрины объединяем
        merged: dict[str, dict] = {}
        for b in data["bonds"]:
            key = b.get("isin") or b.get("ticker") or ""
            if key in merged:
                merged[key]["quantity"] = (merged[key]["quantity"] or 0) + (b["quantity"] or 0)
                merged[key]["value"] = round(merged[key]["value"] + (b["value"] or 0), 2)
            else:
                merged[key] = dict(b)
        item = {
            "issuer": name,
            "value": round(val, 2),
            "share": share,
            "alert": alert,
            "is_ofz": is_ofz_issuer,
            "blocked_for_buy": alert,
            "bonds": list(merged.values()),
        }
        issuers.append(item)
        if alert:
            blocked_issuers.append(name)

    # Events radar: next 30 days
    today = date.today()
    horizon = today + timedelta(days=30)
    events = []
    for m in metas.values():
        if m.offer_date and today <= m.offer_date <= horizon:
            events.append({
                "type": "offer",
                "date": m.offer_date.isoformat(),
                "days_left": (m.offer_date - today).days,
                "ticker": m.secid or m.isin,
                "name": m.shortname,
                "issuer": m.emitent_title,
            })
        if m.maturity_date and today <= m.maturity_date <= horizon:
            events.append({
                "type": "maturity",
                "date": m.maturity_date.isoformat(),
                "days_left": (m.maturity_date - today).days,
                "ticker": m.secid or m.isin,
                "name": m.shortname,
                "issuer": m.emitent_title,
            })
    events.sort(key=lambda e: e["date"])

    return {
        "capital": round(total_value, 2),
        "monthly_coupon_avg": round(annual_coupon / 12, 2),
        "weighted_ytm": round(weighted_ytm_num / weighted_ytm_den, 2) if weighted_ytm_den else None,
        "nearest_payment": nearest,
        "issuers": issuers,
        "blocked_issuers": blocked_issuers,
        "diversification_threshold": max_issuer_share,
        "structure": {
            "ofz": round(ofz_value, 2),
            "corporate": round(corp_value, 2),
            "fixed": round(fixed_value, 2),
            "floater": round(floater_value, 2),
        },
        "events": events,
    }

MONTH_NAMES = ["Январь","Февраль","Март","Апрель","Май","Июнь","Июль","Август","Сентябрь","Октябрь","Ноябрь","Декабрь"]

@router.get("/calendar")
async def calendar(months: int = 12, db: AsyncSession = Depends(get_db), user: User = Depends(get_current_user)):
    pos_res = await db.execute(select(Position).where(Position.user_id == user.id))
    positions = pos_res.scalars().all()
    qty_by_isin = defaultdict(float)
    for p in positions:
        if p.isin:
            qty_by_isin[p.isin] += p.quantity
    isins = list(qty_by_isin.keys())
    if not isins:
        return {"months": []}

    today = date.today()
    # build month range
    start_y, start_m = today.year, today.month
    month_keys = []
    y, m = start_y, start_m
    for _ in range(max(1, min(months, 24))):
        month_keys.append((y, m))
        m += 1
        if m > 12:
            m = 1
            y += 1
    end = date(y, m, 1) - timedelta(days=1)

    cs_res = await db.execute(
        select(CouponSchedule, BondMeta)
        .join(BondMeta, BondMeta.isin == CouponSchedule.isin)
        .where(CouponSchedule.isin.in_(isins), CouponSchedule.coupon_date >= today, CouponSchedule.coupon_date <= end)
        .order_by(CouponSchedule.coupon_date.asc())
    )

    month_map = defaultdict(lambda: {"amount": 0.0, "items": []})
    for cs, mrow in cs_res.all():
        key = (cs.coupon_date.year, cs.coupon_date.month)
        amount = (cs.value_rub or cs.value or 0) * qty_by_isin.get(cs.isin, 0)
        month_map[key]["amount"] += amount
        month_map[key]["items"].append({
            "date": cs.coupon_date.isoformat(),
            "ticker": mrow.secid or mrow.isin,
            "name": mrow.shortname,
            "amount": round(amount, 2),
        })

    result = []
    for (yy, mm) in month_keys:
        data = month_map.get((yy, mm), {"amount": 0.0, "items": []})
        result.append({
            "key": f"{yy}-{mm:02d}",
            "label": f"{MONTH_NAMES[mm-1]} {yy}",
            "amount": round(data["amount"], 2),
            "has_payment": data["amount"] > 0,
            "items": data["items"],
        })
    return {"months": result}


@router.get("/calendar/weeks")
async def calendar_weeks(
    weeks: int = 52,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """52-недельный календарь купонов: недели от текущей (пн–вс)."""
    pos_res = await db.execute(select(Position).where(Position.user_id == user.id))
    positions = pos_res.scalars().all()
    qty_by_isin = defaultdict(float)
    for p in positions:
        if p.isin:
            qty_by_isin[p.isin] += p.quantity
    isins = list(qty_by_isin.keys())

    today = date.today()
    n = max(1, min(int(weeks), 53))
    start = today - timedelta(days=today.weekday())  # понедельник текущей недели
    end = start + timedelta(days=7 * n - 1)

    if not isins:
        return {"weeks": [], "from": start.isoformat(), "to": end.isoformat(),
                "total": 0.0, "payment_weeks": 0, "weeks_count": n}

    cs_res = await db.execute(
        select(CouponSchedule, BondMeta)
        .join(BondMeta, BondMeta.isin == CouponSchedule.isin)
        .where(
            CouponSchedule.isin.in_(isins),
            CouponSchedule.coupon_date >= today,
            CouponSchedule.coupon_date <= end,
        )
        .order_by(CouponSchedule.coupon_date.asc())
    )

    week_map = defaultdict(lambda: {"amount": 0.0, "items": []})
    for cs, mrow in cs_res.all():
        idx = (cs.coupon_date - start).days // 7
        amount = (cs.value_rub or cs.value or 0) * qty_by_isin.get(cs.isin, 0)
        week_map[idx]["amount"] += amount
        week_map[idx]["items"].append({
            "date": cs.coupon_date.isoformat(),
            "ticker": mrow.secid or mrow.isin,
            "name": mrow.shortname,
            "amount": round(amount, 2),
        })

    result = []
    for i in range(n):
        ws = start + timedelta(days=7 * i)
        we = ws + timedelta(days=6)
        data = week_map.get(i, {"amount": 0.0, "items": []})
        iso_year, iso_week, _ = ws.isocalendar()
        result.append({
            "key": f"{iso_year}-W{iso_week:02d}",
            "label": f"{ws.strftime('%d.%m')} – {we.strftime('%d.%m')}",
            "start": ws.isoformat(),
            "end": we.isoformat(),
            "amount": round(data["amount"], 2),
            "has_payment": data["amount"] > 0,
            "items": data["items"],
        })

    total = round(sum(w["amount"] for w in result), 2)
    return {
        "weeks": result,
        "from": start.isoformat(),
        "to": end.isoformat(),
        "total": total,
        "payment_weeks": sum(1 for w in result if w["has_payment"]),
        "weeks_count": n,
    }
