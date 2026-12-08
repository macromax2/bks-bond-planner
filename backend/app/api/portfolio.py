from __future__ import annotations

from datetime import date
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_user
from app.db.session import get_db
from app.models.bond_meta import BondMeta
from app.models.coupon_schedule import CouponSchedule
from app.models.position import Position
from app.models.transaction import Transaction
from app.models.user import User

router = APIRouter(prefix="/portfolio", tags=["portfolio"])


def kind_of(p: Position, m: BondMeta | None) -> str:
    """bond | etf | cash | other — по типу инструмента из БКС (есть ли метаданные MOEX)."""
    k = (p.instrument_type or "").lower()
    if any(x in k for x in ("currency", "cash", "money")):
        return "cash"
    if any(x in k for x in ("etf", "fund", "pif")):
        return "etf"
    if "bond" in k or m is not None or (not k and p.isin):
        return "bond"
    return "other"


@router.get("/positions")
async def list_positions(db: AsyncSession = Depends(get_db), user: User = Depends(get_current_user)):
    res = await db.execute(select(Position).where(Position.user_id == user.id).order_by(Position.ticker))
    items = res.scalars().all()
    isins = [p.isin for p in items if p.isin]
    meta_res = await db.execute(select(BondMeta).where(BondMeta.isin.in_(isins))) if isins else None
    metas = {m.isin: m for m in (meta_res.scalars().all() if meta_res else [])}

    out = []
    for p in items:
        m = metas.get(p.isin or "")
        out.append({
            "id": p.id,
            "account": p.account,
            "ticker": p.ticker,
            "isin": p.isin,
            "name": (m.shortname if m else None) or p.name or p.ticker,
            "issuer": m.emitent_title if m else None,
            "class_code": p.class_code,
            "exchange": p.exchange,
            "instrument_type": p.instrument_type,
            "kind": kind_of(p, m),
            "quantity": p.quantity,
            "average_price": p.average_price,
            "current_price": p.current_price,
            "accrued_income": p.accrued_income,
            "current_value": p.current_value,
            "currency": p.currency or "RUB",
            "next_coupon_date": m.next_coupon_date.isoformat() if (m and m.next_coupon_date) else None,
            "snapshot_at": p.snapshot_at.isoformat() if p.snapshot_at else None,
        })
    order = {"bond": 0, "etf": 1, "cash": 2, "other": 3}
    out.sort(key=lambda x: (order.get(x["kind"], 9), (x["name"] or "").lower()))
    return out


@router.get("/transactions")
async def list_transactions(
    kind: Optional[str] = Query(None, description="trade|coupon|amortization|dividend|other"),
    limit: int = Query(200, ge=1, le=1000),
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
):
    stmt = select(Transaction).where(Transaction.user_id == user.id).order_by(
        Transaction.occurred_at.desc().nullslast(), Transaction.id.desc()
    ).limit(limit)
    if kind:
        stmt = stmt.where(Transaction.kind == kind)
    res = await db.execute(stmt)
    items = res.scalars().all()
    return [
        {
            "id": t.id,
            "external_id": t.external_id,
            "kind": t.kind,
            "operation_type": t.operation_type,
            "ticker": t.ticker,
            "isin": t.isin,
            "quantity": t.quantity,
            "amount": t.amount,
            "currency": t.currency,
            "occurred_at": t.occurred_at.isoformat() if t.occurred_at else None,
            "description": t.description,
        }
        for t in items
    ]


@router.post("/enrich")
async def enrich_portfolio(
    with_schedule: bool = Query(True, description="Тянуть график купонов (MOEX bondization)"),
    limit_isin: int = Query(6, ge=1, le=200),
    only_missing: bool = Query(
        True, description="Только бумаги без данных MOEX (пошаговое обогащение с клиента)"
    ),
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """Обогащение MOEX ISS по ISIN/тикерам из портфеля: котировки/НКД/YTM/ликвидность + график купонов.

    Обрабатывает не больше `limit_isin` бумаг за вызов: на serverless-хостинге
    запрос ограничен по времени, поэтому клиент вызывает эндпоинт несколько раз,
    пока `remaining` не станет 0.
    """
    from app.services.moex_service import MoexService, position_refs

    refs = await position_refs(db, user.id)
    if not refs:
        return {
            "enriched": [],
            "failed": [],
            "not_found": [],
            "remaining": 0,
            "message": "В портфеле нет бумаг для обогащения",
        }

    if only_missing:
        known = set((await db.execute(select(BondMeta.isin))).scalars().all())
        refs = [r for r in refs if r["ref"] not in known]

    total_missing = len(refs)
    refs = refs[:limit_isin]

    svc = MoexService(db)
    result = await svc.enrich_many(refs, with_schedule=with_schedule)
    # remaining считаем по факту: сколько бумаг из порции не получило данных MOEX
    # (не найдено / ошибка сети). Так клиент видит реальный остаток и не крутится в цикле.
    result["remaining"] = max(0, total_missing - len(result["enriched"]))

    # обновить цены позиций из MOEX-данных
    if result["enriched"]:
        res_meta = await db.execute(select(BondMeta).where(BondMeta.isin.in_(result["enriched"])))
        metas = {m.isin: m for m in res_meta.scalars().all()}
        res_pos = await db.execute(select(Position).where(Position.user_id == user.id))
        updated = 0
        for p in res_pos.scalars().all():
            m = metas.get(p.isin or "") or metas.get(p.ticker or "")
            if m and m.market_price:
                p.current_price = m.market_price
                aci = p.accrued_income if p.accrued_income is not None else (m.aci or 0)
                p.current_value = round((m.market_price + aci) * (p.quantity or 0), 2)
                updated += 1
        await db.commit()
        result["positions_price_updated"] = updated
    return result


@router.get("/bond")
async def bond_card(
    key: str = Query(..., min_length=1, description="ISIN, тикер или SECID бумаги из портфеля"),
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """Карточка бумаги из портфеля: цена и НКД, сколько выплачено и сколько осталось,
    сроки погашения/оферт, доходность и история выплат.

    Ключом служит ISIN, тикер или SECID — любой из них, который есть в позициях.
    """
    from app.api.dashboard import _position_value

    def up(v: Optional[str]) -> str:
        return (v or "").strip().upper()

    target = up(key)
    pos_res = await db.execute(select(Position).where(Position.user_id == user.id))
    positions = pos_res.scalars().all()

    isins = [p.isin for p in positions if p.isin]
    metas: dict[str, BondMeta] = {}
    if isins:
        mres = await db.execute(select(BondMeta).where(BondMeta.isin.in_(isins)))
        metas = {m.isin: m for m in mres.scalars().all()}

    meta = next((m for m in metas.values() if up(m.isin) == target or up(m.secid) == target), None)
    if meta is None:
        mres = await db.execute(
            select(BondMeta).where((BondMeta.isin == target) | (BondMeta.secid == target))
        )
        meta = mres.scalar_one_or_none()

    matched = [p for p in positions if up(p.isin) == target or up(p.ticker) == target]
    if not matched and meta:
        want = {up(meta.isin), up(meta.secid)}
        matched = [p for p in positions if up(p.isin) in want or up(p.ticker) in want]
    if not matched:
        raise HTTPException(status_code=404, detail="Бумага не найдена в портфеле — нажмите «Синхронизировать»")

    # все варианты написания бумаги, чтобы поймать операции БКС (ISIN или SECID)
    keys = {target}
    keys |= {up(p.isin) for p in matched if p.isin}
    keys |= {up(p.ticker) for p in matched if p.ticker}
    if meta:
        keys |= {up(meta.isin), up(meta.secid)}
    keys.discard("")

    qty = sum(float(p.quantity or 0) for p in matched)
    value = sum(_position_value(p, meta) for p in matched)
    with_avg = [p for p in matched if p.average_price is not None and p.quantity]
    average_price = (
        sum(float(p.average_price) * float(p.quantity) for p in with_avg)
        / sum(float(p.quantity) for p in with_avg)
        if with_avg
        else None
    )
    current_price = next((p.current_price for p in matched if p.current_price is not None), None)
    if current_price is None and meta:
        current_price = meta.market_price
    aci = next((p.accrued_income for p in matched if p.accrued_income is not None), None)
    if aci is None and meta and meta.aci is not None:
        aci = float(meta.aci)

    # --- выплаты по операциям БКС (реально полученные деньги) ---
    tx_res = await db.execute(
        select(Transaction)
        .where(
            Transaction.user_id == user.id,
            Transaction.kind.in_(("coupon", "amortization", "dividend")),
        )
        .order_by(Transaction.occurred_at.desc().nullslast(), Transaction.id.desc())
    )
    income_tx = [t for t in tx_res.scalars().all() if up(t.isin) in keys or up(t.ticker) in keys]
    received = sum(abs(float(t.amount)) for t in income_tx if t.amount is not None)
    payments = [
        {
            "date": t.occurred_at.isoformat() if t.occurred_at else None,
            "kind": t.kind,
            "type": t.operation_type or t.description,
            "amount": round(abs(float(t.amount)), 2) if t.amount is not None else None,
        }
        for t in income_tx[:10]
    ]

    # --- первая покупка (для «с момента покупки») ---
    tr_res = await db.execute(
        select(Transaction)
        .where(Transaction.user_id == user.id, Transaction.kind == "trade")
        .order_by(Transaction.occurred_at.asc().nullslast(), Transaction.id.asc())
    )
    trades = [t for t in tr_res.scalars().all() if up(t.isin) in keys or up(t.ticker) in keys]
    first_buy = trades[0].occurred_at if trades else None

    # --- график купонов MOEX: прошлое и будущее ---
    today = date.today()
    paid_count = paid_amount = 0
    future_count = future_amount = 0
    upcoming: list[dict] = []
    next_payment: dict | None = None
    past_since_purchase = {"count": 0, "amount": 0.0}
    if meta:
        cs_res = await db.execute(
            select(CouponSchedule)
            .where(CouponSchedule.isin == meta.isin)
            .order_by(CouponSchedule.coupon_date.asc())
        )
        rows = list(cs_res.scalars().all())

        def per_unit(c: CouponSchedule) -> float:
            return float(c.value_rub if c.value_rub is not None else (c.value or 0))

        since = first_buy.date() if first_buy else None
        for c in rows:
            amount = per_unit(c) * (qty or 1)
            if c.coupon_date < today:
                paid_count += 1
                paid_amount += amount
                if since is None or c.coupon_date >= since:
                    past_since_purchase["count"] += 1
                    past_since_purchase["amount"] += amount
            else:
                future_count += 1
                future_amount += amount
                item = {"date": c.coupon_date.isoformat(), "amount": round(amount, 2)}
                if next_payment is None:
                    next_payment = {**item, "per_unit": per_unit(c)}
                if len(upcoming) < 8:
                    upcoming.append(item)

    invested = round(average_price * qty, 2) if average_price is not None else None
    profit = round(value + received - invested, 2) if invested is not None else None

    return {
        "key": key,
        "kind": kind_of(matched[0], meta),
        "name": (meta.shortname if meta else None) or matched[0].name or matched[0].ticker,
        "issuer": meta.emitent_title if meta else None,
        "isin": meta.isin if meta else matched[0].isin,
        "ticker": (meta.secid if meta else None) or matched[0].ticker,
        "quantity": qty,
        "average_price": round(average_price, 4) if average_price is not None else None,
        "current_price": current_price,
        "aci": round(float(aci), 4) if aci is not None else None,
        "aci_total": round(float(aci or 0) * qty, 2) if aci is not None else None,
        "value": round(value, 2),
        "currency": matched[0].currency or "RUB",
        "updated_at": (
            max(p.snapshot_at for p in matched if p.snapshot_at).isoformat()
            if any(p.snapshot_at for p in matched)
            else None
        ),
        "positions": [
            {
                "account": p.account,
                "quantity": p.quantity,
                "average_price": p.average_price,
                "current_price": p.current_price,
                "accrued_income": p.accrued_income,
                "current_value": round(_position_value(p, meta), 2),
            }
            for p in matched
        ],
        "meta": (
            {
                "nominal": meta.nominal,
                "faceunit": meta.faceunit,
                "coupon_value": meta.coupon_value,
                "coupon_percent": meta.coupon_percent,
                "coupon_period": meta.coupon_period,
                "coupon_type": meta.coupon_type,
                "next_coupon_date": meta.next_coupon_date.isoformat() if meta.next_coupon_date else None,
                "maturity_date": meta.maturity_date.isoformat() if meta.maturity_date else None,
                "offer_date": meta.offer_date.isoformat() if meta.offer_date else None,
                "ytm": meta.ytm,
                "duration": meta.duration,
                "market_price": meta.market_price,
                "aci": meta.aci,
                "trades_count": meta.trades_count,
                "traded_value": meta.traded_value,
                "is_ofz": bool(meta.is_ofz),
                "rating": meta.rating,
                "list_level": meta.list_level,
            }
            if meta
            else None
        ),
        "coupon": (
            {
                "paid": {"count": paid_count, "amount": round(paid_amount, 2)},
                "since_purchase": {
                    "count": past_since_purchase["count"],
                    "amount": round(past_since_purchase["amount"], 2),
                    "date": first_buy.isoformat() if first_buy else None,
                },
                "future": {"count": future_count, "amount": round(future_amount, 2)},
                "next": next_payment,
                "upcoming": upcoming,
            }
            if meta
            else None
        ),
        "payments": payments,
        "stats": {
            "invested": invested,
            "received": round(received, 2),
            "payments_count": len(income_tx),
            "profit": profit,
            "first_buy_at": first_buy.isoformat() if first_buy else None,
        },
    }
