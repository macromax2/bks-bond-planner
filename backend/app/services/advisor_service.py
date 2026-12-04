from __future__ import annotations

import json
from collections import defaultdict
from datetime import date, timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.bond_meta import BondMeta
from app.models.coupon_schedule import CouponSchedule
from app.models.position import Position
from app.models.user import User

RATING_ORDER = ["D","C","CC","CCC-","CCC","CCC+","B-","B","B+","BB-","BB","BB+","BBB-","BBB","BBB+","A-","A","A+","AA-","AA","AA+","AAA"]
RATING_RANK = {r:i for i,r in enumerate(RATING_ORDER)}

def rating_rank(r):
    if not r: return -1
    return RATING_RANK.get(str(r).upper().strip(), -1)


def liquidity(m) -> dict[str, Any]:
    """Оценка ликвидности: ОФЗ + листинг 1-2 + число сделок (MOEX NUMTRADES)."""
    if not m:
        return {"score": 0, "label": "нет данных", "liquid": False}
    trades = m.trades_count or 0
    level = m.list_level
    if m.is_ofz:
        score, label = 3, "высокая (ОФЗ)"
    elif level == 1 and trades >= 50:
        score, label = 3, "высокая"
    elif level in (1, 2) or trades >= 20:
        score, label = 2, "средняя"
    elif trades >= 5 or level == 3:
        score, label = 1, "низкая"
    else:
        score, label = 0, "нет данных"
    return {"score": score, "label": label, "liquid": score >= 2}


def settlement_deadline(record_date: date) -> date:
    """Купить успеть до: дата фиксации - 2 календарных дня (T+1 расчеты + запас)."""
    return record_date - timedelta(days=2)

DEFAULT_SETTINGS = {
    "max_issuer_share": 0.10,
    "target_monthly_coupon": 50000,
    "monthly_topup": 15000,
    "reinvest_coupons": True,
    "target_ofz_share": 0.60,
    "target_floater_share": 0.30,
    "ladder_target_qty": 50,
}


def load_settings(user: User) -> dict[str, Any]:
    data = dict(DEFAULT_SETTINGS)
    if user.strategy_settings_json:
        try:
            data.update(json.loads(user.strategy_settings_json))
        except Exception:
            pass
    return data


def _week_key(d: date) -> str:
    iso = d.isocalendar()
    return f"{iso.year}-W{iso.week:02d}"


def _week_start(d: date) -> date:
    return d - timedelta(days=d.weekday())


async def _portfolio_context(db: AsyncSession, user: User):
    pos_res = await db.execute(select(Position).where(Position.user_id == user.id))
    positions = pos_res.scalars().all()
    isins = [p.isin for p in positions if p.isin]
    meta_res = await db.execute(select(BondMeta).where(BondMeta.isin.in_(isins))) if isins else None
    metas = {m.isin: m for m in (meta_res.scalars().all() if meta_res else [])}

    total_value = 0.0
    annual_coupon = 0.0
    issuer_values: dict[str, float] = defaultdict(float)
    issuer_is_ofz: dict[str, bool] = {}
    ofz_value = 0.0
    floater_value = 0.0
    for p in positions:
        m = metas.get(p.isin or "")
        price = p.current_price or (m.market_price if m else None) or p.average_price or 0
        aci = float(m.aci) if (m and m.aci is not None) else 0.0
        val = (price + aci) * p.quantity
        total_value += val
        issuer = (m.emitent_title if m else None) or "Неизвестно"
        issuer_values[issuer] += val
        issuer_is_ofz[issuer] = issuer_is_ofz.get(issuer, False) or bool(m.is_ofz) if m else issuer_is_ofz.get(issuer, False)
        if m:
            if m.coupon_value and m.coupon_period:
                annual_coupon += (365 / m.coupon_period) * m.coupon_value * p.quantity
            if m.is_ofz:
                ofz_value += val
            if (m.coupon_type or "fixed") == "floater":
                floater_value += val

    return {
        "positions": positions,
        "metas": metas,
        "isins": isins,
        "total_value": total_value,
        "annual_coupon": annual_coupon,
        "issuer_values": issuer_values,
        "issuer_is_ofz": issuer_is_ofz,
        "ofz_value": ofz_value,
        "floater_value": floater_value,
    }


def _blocked_issuers(ctx: dict[str, Any], max_share: float) -> set[str]:
    total = ctx["total_value"] or 0
    blocked = set()
    for issuer, val in ctx["issuer_values"].items():
        share = val / total if total else 0
        is_ofz = ctx["issuer_is_ofz"].get(issuer, False) or issuer == "Минфин России"
        if share > max_share and not is_ofz:
            blocked.add(issuer)
    return blocked


async def _candidate_universe(db: AsyncSession) -> list[BondMeta]:
    # Demo/MVP: use bonds known in DB. In production this should query MOEX screener.
    res = await db.execute(select(BondMeta).where(BondMeta.shortname.is_not(None)))
    rows = res.scalars().all()
    # prefer liquid
    def score(m: BondMeta):
        li = liquidity(m)
        return (li["score"], m.trades_count or 0, m.ytm or 0)
    rows.sort(key=score, reverse=True)
    return rows


async def strategy_weekly_coupons(db: AsyncSession, user: User, weeks: int = 52) -> dict[str, Any]:
    settings = load_settings(user)
    ctx = await _portfolio_context(db, user)
    blocked = _blocked_issuers(ctx, float(settings.get("max_issuer_share", 0.10)))
    today = date.today()
    end = today + timedelta(weeks=weeks)

    # current portfolio payments by week
    week_payments: dict[str, float] = defaultdict(float)
    if ctx["isins"]:
        cs_res = await db.execute(
            select(CouponSchedule).where(
                CouponSchedule.isin.in_(ctx["isins"]),
                CouponSchedule.coupon_date >= today,
                CouponSchedule.coupon_date <= end,
            )
        )
        qty_by_isin = defaultdict(float)
        for p in ctx["positions"]:
            if p.isin:
                qty_by_isin[p.isin] += p.quantity
        for cs in cs_res.scalars().all():
            amt = (cs.value_rub or cs.value or 0) * qty_by_isin.get(cs.isin, 0)
            week_payments[_week_key(cs.coupon_date)] += amt

    # build empty weeks
    empty_weeks = []
    cur = _week_start(today)
    for _ in range(weeks):
        k = _week_key(cur)
        if week_payments.get(k, 0.0) <= 0:
            empty_weeks.append({"week": k, "week_start": cur.isoformat()})
        cur += timedelta(days=7)

    # candidate payments map by week
    candidates = await _candidate_universe(db)
    cand_isins = [c.isin for c in candidates if c.isin]
    cand_cs_map: dict[str, list[dict[str, Any]]] = defaultdict(list)
    if cand_isins:
        cs_res = await db.execute(
            select(CouponSchedule, BondMeta)
            .join(BondMeta, BondMeta.isin == CouponSchedule.isin)
            .where(CouponSchedule.isin.in_(cand_isins), CouponSchedule.coupon_date >= today, CouponSchedule.coupon_date <= end)
            .order_by(CouponSchedule.coupon_date.asc())
        )
        for cs, m in cs_res.all():
            rec = cs.record_date or (cs.coupon_date - timedelta(days=1))
            # T+1/registry: расчеты Т+1, поэтому покупаем не позже чем за 2 дня до даты фиксации
            buy_until = settlement_deadline(rec)
            eligible_by_settlement = buy_until >= today
            wk = _week_key(cs.coupon_date)
            issuer = m.emitent_title or "Неизвестно"
            blocked_by_issuer = issuer in blocked
            li = liquidity(m)
            liquid = li["liquid"]
            cand_cs_map[wk].append({
                "isin": m.isin,
                "ticker": m.secid or m.isin,
                "name": m.shortname,
                "issuer": issuer,
                "rating": m.rating,
                "rating_rank": rating_rank(m.rating),
                "coupon_date": cs.coupon_date.isoformat(),
                "record_date": rec.isoformat(),
                "coupon_value": cs.value_rub or cs.value,
                "ytm": m.ytm,
                "price": m.market_price,
                "aci": m.aci,
                "liquid": liquid,
                "liquidity": li["label"],
                "trades_count": m.trades_count,
                "buy_until": buy_until.isoformat(),
                "eligible_by_settlement": eligible_by_settlement,
                "blocked_by_issuer": blocked_by_issuer,
                "coupon_type": m.coupon_type,
            })

    suggestions = []
    for ew in empty_weeks[:20]:  # limit output
        week_cands = cand_cs_map.get(ew["week"], [])
        # sort: eligible, not blocked, liquid, ytm desc
        week_cands.sort(key=lambda x: (
            1 if x["eligible_by_settlement"] else 0,
            0 if x["blocked_by_issuer"] else 1,
            1 if x["liquid"] else 0,
            x["ytm"] or 0,
        ), reverse=True)
        suggestions.append({
            **ew,
            "candidates": week_cands[:5],
        })

    return {
        "strategy": "weekly_coupons",
        "empty_weeks_count": len(empty_weeks),
        "empty_weeks": suggestions,
        "blocked_issuers": sorted(blocked),
        "notes": [
            "Т+1/реестр: у каждого кандидата есть поле buy_until — успеть купить не позже этой даты, иначе купон за эту дату не получите.",
            "Ликвидность по MOEX: ОФЗ и листинг 1-2 уровня + число сделок (NUMTRADES).",
            "Эмитенты сверх порога диверсификации исключаются из рекомендаций на покупку.",
        ],
    }


async def strategy_ladder(db: AsyncSession, user: User, issuer_targets: dict[str, int] | None = None) -> dict[str, Any]:
    settings = load_settings(user)
    ctx = await _portfolio_context(db, user)
    blocked = _blocked_issuers(ctx, float(settings.get("max_issuer_share", 0.10)))
    default_target = int(settings.get("ladder_target_qty", 50) or 50)
    saved_targets = settings.get("ladder_issuer_targets") or {}
    if issuer_targets is None:
        issuer_targets = saved_targets if isinstance(saved_targets, dict) else {}
    else:
        # merge: keep saved for issuers not passed? no, explicit request wins
        issuer_targets = issuer_targets

    items = []
    issuer_totals: dict[str, dict[str, Any]] = {}
    for p in ctx["positions"]:
        m = ctx["metas"].get(p.isin or "")
        issuer = (m.emitent_title if m else None) or "Неизвестно"
        t = issuer_targets.get(issuer, default_target)
        try:
            t = int(t)
        except Exception:
            t = default_target
        t = max(0, min(t, 100000))
        price = p.current_price or (m.market_price if m else None) or p.average_price or 0
        aci = float(m.aci) if (m and m.aci is not None) else 0.0
        cur_qty = float(p.quantity or 0)
        buy_qty = max(0, t - int(cur_qty))
        cost = buy_qty * (price + aci)
        blocked_by_issuer = issuer in blocked
        it = issuer_totals.setdefault(issuer, {"issuer": issuer, "target_qty": t, "current_qty": 0.0, "buy_qty": 0, "estimated_cost": 0.0, "blocked": blocked_by_issuer})
        it["current_qty"] += cur_qty
        it["buy_qty"] += buy_qty
        it["estimated_cost"] += cost
        items.append({
            "ticker": m.secid if m else p.ticker,
            "isin": p.isin,
            "name": m.shortname if m else p.ticker,
            "issuer": issuer,
            "rating": m.rating if m else None,
            "rating_rank": rating_rank(m.rating) if m else -1,
            "current_qty": cur_qty,
            "target_qty": t,
            "buy_qty": buy_qty,
            "price": price,
            "aci": aci,
            "estimated_cost": round(cost, 2),
            "blocked_by_issuer": blocked_by_issuer,
            "can_buy": buy_qty > 0 and not blocked_by_issuer,
        })
    items.sort(key=lambda x: (x["issuer"], -x["buy_qty"], x["ticker"] or ""))
    total_cost = round(sum(i["estimated_cost"] for i in items if i["can_buy"]), 2)
    issuer_summary = []
    for v in issuer_totals.values():
        v["current_qty"] = round(v["current_qty"], 2)
        v["estimated_cost"] = round(v["estimated_cost"], 2)
        issuer_summary.append(v)
    issuer_summary.sort(key=lambda x: x["issuer"])
    return {
        "strategy": "ladder",
        "default_target_qty": default_target,
        "issuer_targets": {k["issuer"]: k["target_qty"] for k in issuer_summary},
        "total_estimated_cost": total_cost,
        "items": items,
        "issuer_summary": issuer_summary,
        "blocked_issuers": sorted(blocked),
        "notes": [
            "Цель задаётся по каждому эмитенту: сколько штук хотите держать по бумагам этого эмитента.",
            "Бумаги эмитентов сверх порога диверсификации помечены как заблокированные для докупки.",
        ],
    }


async def strategy_balance(db: AsyncSession, user: User) -> dict[str, Any]:
    settings = load_settings(user)
    ctx = await _portfolio_context(db, user)
    blocked = _blocked_issuers(ctx, float(settings.get("max_issuer_share", 0.10)))
    total = ctx["total_value"] or 0
    cur_ofz = (ctx["ofz_value"] / total) if total else 0
    cur_floater = (ctx["floater_value"] / total) if total else 0
    target_ofz = float(settings.get("target_ofz_share", 0.60))
    target_floater = float(settings.get("target_floater_share", 0.30))

    ofz_gap = max(0.0, target_ofz - cur_ofz) * total
    floater_gap = max(0.0, target_floater - cur_floater) * total

    candidates = await _candidate_universe(db)
    def pick(kind: str):
        res = []
        for m in candidates:
            issuer = m.emitent_title or "Неизвестно"
            is_floater = (m.coupon_type or "fixed") == "floater"
            ok = (m.is_ofz is True) if kind == "ofz" else (is_floater and not m.is_ofz)
            if not ok:
                continue
            res.append({
                "isin": m.isin,
                "ticker": m.secid or m.isin,
                "name": m.shortname,
                "issuer": issuer,
                "rating": m.rating,
                "rating_rank": rating_rank(m.rating),
                "ytm": m.ytm,
                "price": m.market_price,
                "aci": m.aci,
                "coupon_type": m.coupon_type,
                "is_ofz": bool(m.is_ofz),
                "liquid": liquidity(m)["liquid"],
                "liquidity": liquidity(m)["label"],
                "trades_count": m.trades_count,
                "list_level": m.list_level,
                "blocked_by_issuer": issuer in blocked,
            })
        res.sort(key=lambda x: (0 if not x["blocked_by_issuer"] else 1, -(x["ytm"] or 0)))
        return [x for x in res if not x["blocked_by_issuer"]][:5]

    return {
        "strategy": "balance",
        "current": {"ofz_share": cur_ofz, "floater_share": cur_floater, "total": total},
        "targets": {"ofz_share": target_ofz, "floater_share": target_floater},
        "gaps_rub": {"ofz": round(ofz_gap, 2), "floater": round(floater_gap, 2)},
        "suggestions": {
            "ofz": pick("ofz"),
            "floater": pick("floater"),
        },
        "blocked_issuers": sorted(blocked),
        "notes": [
            "Стратегия балансирует долю ОФЗ и флоатеров к целевым значениям из настроек.",
            "Покупки предлагаются только по эмитентам, не превышающим порог диверсификации.",
        ],
    }


async def goal_calculator(db: AsyncSession, user: User, target_monthly_coupon: float | None = None, assumed_ytm: float | None = None) -> dict[str, Any]:
    settings = load_settings(user)
    ctx = await _portfolio_context(db, user)
    target = float(target_monthly_coupon if target_monthly_coupon is not None else settings.get("target_monthly_coupon", 50000))
    current_monthly = (ctx["annual_coupon"] / 12) if ctx["annual_coupon"] else 0.0
    gap_monthly = max(0.0, target - current_monthly)
    # assumed yield: explicit, else portfolio weighted approx from current yield? fallback 14%
    ytm = float(assumed_ytm) if assumed_ytm is not None else 14.0
    required_additional_capital = (gap_monthly * 12 / (ytm / 100)) if ytm > 0 else None
    required_total_capital = (target * 12 / (ytm / 100)) if ytm > 0 else None
    return {
        "strategy": "goal",
        "target_monthly_coupon": round(target, 2),
        "current_monthly_coupon": round(current_monthly, 2),
        "gap_monthly_coupon": round(gap_monthly, 2),
        "assumed_ytm_pct": ytm,
        "required_additional_capital": round(required_additional_capital, 2) if required_additional_capital is not None else None,
        "required_total_capital": round(required_total_capital, 2) if required_total_capital is not None else None,
        "current_capital": round(ctx["total_value"], 2),
        "notes": [
            "Расчёт ориентировочный: требуемый капитал = целевой годовой купон / предполагаемая доходность.",
            "Фактический результат зависит от цены покупки, НКД, купонных периодов, налогов и изменений ставок.",
        ],
    }


async def investment_plan(
    db: AsyncSession,
    user: User,
    target_monthly_coupon: float,
    assumed_ytm: float = 14.0,
    horizon_months: int = 12,
    monthly_contribution: float = 0.0,
) -> dict[str, Any]:
    settings = load_settings(user)
    ctx = await _portfolio_context(db, user)
    blocked = _blocked_issuers(ctx, float(settings.get("max_issuer_share", 0.10)))
    today = date.today()
    horizon_months = max(1, min(int(horizon_months), 120))
    horizon_end = today + timedelta(days=horizon_months * 30)

    goal = await goal_calculator(db, user, target_monthly_coupon=target_monthly_coupon, assumed_ytm=assumed_ytm)
    add_cap = float(goal.get("required_additional_capital") or 0.0)
    monthly_contribution = max(0.0, float(monthly_contribution or 0.0))
    months_to_goal = (int((add_cap + monthly_contribution - 1) // monthly_contribution) if monthly_contribution > 0 else None)

    # Candidate allocation: respect blocked issuers and simple structure targets
    candidates = await _candidate_universe(db)
    picks = []
    for m in candidates:
        issuer = m.emitent_title or "Неизвестно"
        if issuer in blocked:
            continue
        liquid = liquidity(m)["liquid"]
        if not liquid:
            continue
        picks.append(m)

    # Prefer mix: target ofz/floater/corp from settings, but simple fallback
    target_ofz = float(settings.get("target_ofz_share", 0.60))
    target_floater = float(settings.get("target_floater_share", 0.30))
    target_corp_fixed = max(0.0, 1.0 - target_ofz - target_floater)

    buckets = {
        "ОФЗ": [m for m in picks if m.is_ofz],
        "Флоатеры": [m for m in picks if (not m.is_ofz and (m.coupon_type or "fixed") == "floater")],
        "Корп. фикс": [m for m in picks if (not m.is_ofz and (m.coupon_type or "fixed") != "floater")],
    }
    bucket_weights = {"ОФЗ": target_ofz, "Флоатеры": target_floater, "Корп. фикс": target_corp_fixed}
    # normalize over non-empty buckets
    active = {k: v for k, v in buckets.items() if v}
    tw = sum(bucket_weights[k] for k in active) or 1.0
    alloc = []
    for k, ms in active.items():
        w = bucket_weights[k] / tw
        # pick top 2 by ytm within bucket
        ms = sorted(ms, key=lambda x: (x.ytm or 0), reverse=True)[:2]
        per = w / len(ms) if ms else 0
        for m in ms:
            amount = add_cap * per
            price = (m.market_price or 0) + (m.aci or 0)
            qty = int(amount // price) if price > 0 else 0
            alloc.append({
                "bucket": k,
                "isin": m.isin,
                "ticker": m.secid or m.isin,
                "name": m.shortname,
                "issuer": m.emitent_title,
                "rating": m.rating,
                "ytm": m.ytm,
                "price": m.market_price,
                "aci": m.aci,
                "share_pct": round(per * 100, 2),
                "planned_amount": round(amount, 2),
                "estimated_qty": qty,
                "monthly_amount": round((monthly_contribution * per), 2) if monthly_contribution > 0 else None,
            })
    # normalize share rounding
    ssum = sum(a["share_pct"] for a in alloc) or 1
    if alloc:
        diff = round(100.0 - ssum, 2)
        alloc[0]["share_pct"] = round(alloc[0]["share_pct"] + diff, 2)

    # Maturity replacements
    replacements = []
    for p in ctx["positions"]:
        m = ctx["metas"].get(p.isin or "")
        if not m or not m.maturity_date:
            continue
        if m.maturity_date <= horizon_end:
            # find similar candidate: same bucket type, not same isin, not blocked, liquid
            def same_bucket(x: BondMeta, _m: BondMeta = m) -> bool:
                if _m.is_ofz:
                    return bool(x.is_ofz)
                m_f = (_m.coupon_type or "fixed") == "floater"
                x_f = (x.coupon_type or "fixed") == "floater"
                return (not x.is_ofz) and (m_f == x_f)
            sim = []
            for x in candidates:
                issuer = x.emitent_title or "Неизвестно"
                if x.isin == m.isin or issuer in blocked:
                    continue
                if not same_bucket(x):
                    continue
                sim.append(x)
            sim.sort(key=lambda x: (liquidity(x)["score"], x.ytm or 0), reverse=True)
            repl = sim[0] if sim else None
            replacements.append({
                "ticker": m.secid or m.isin,
                "name": m.shortname,
                "isin": m.isin,
                "maturity_date": m.maturity_date.isoformat(),
                "action": "Заменить на аналогичный после погашения/окончания срока",
                "replacement": ({
                    "ticker": repl.secid or repl.isin,
                    "name": repl.shortname,
                    "isin": repl.isin,
                    "issuer": repl.emitent_title,
                    "rating": repl.rating,
                    "ytm": repl.ytm,
                } if repl else None),
            })

    schedule = []
    if monthly_contribution > 0 and add_cap > 0:
        remaining = add_cap
        for i in range(min(months_to_goal or 0, 60)):
            pay = min(monthly_contribution, remaining)
            d = date(today.year + (today.month - 1 + i + 1) // 12, (today.month - 1 + i + 1) % 12 + 1, 1)
            schedule.append({"month": i + 1, "date": d.isoformat(), "amount": round(pay, 2), "remaining_after": round(max(0, remaining - pay), 2)})
            remaining -= pay
            if remaining <= 0:
                break

    return {
        "goal": goal,
        "horizon_months": horizon_months,
        "horizon_end": horizon_end.isoformat(),
        "monthly_contribution": round(monthly_contribution, 2),
        "months_to_goal": months_to_goal,
        "allocation": alloc,
        "maturity_replacements": replacements,
        "contribution_schedule": schedule,
        "notes": [
            "Пропорции рассчитаны по доступным ликвидным бумагам с учётом порога диверсификации и целевой структуры ОФЗ/флоатеры/корп. фикс.",
            "Если сумма за раз недоступна, используйте ежемесячный взнос: план показывает ориентировочную сумму на каждый месяц и доли по бумагам.",
            "Бумаги с погашением до конца горизонта требуют замены на аналогичный выпуск по типу/риску/сроку.",
        ],
    }


async def get_recommendations(db: AsyncSession, user: User) -> dict[str, Any]:
    settings = load_settings(user)
    weekly = await strategy_weekly_coupons(db, user)
    ladder = await strategy_ladder(db, user)
    balance = await strategy_balance(db, user)
    goal = await goal_calculator(db, user, target_monthly_coupon=float(settings.get("target_monthly_coupon", 50000)))
    return {
        "settings": settings,
        "weekly_coupons": weekly,
        "ladder": ladder,
        "balance": balance,
        "goal": goal,
    }
