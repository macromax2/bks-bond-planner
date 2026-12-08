from __future__ import annotations

from typing import Optional

from fastapi import APIRouter, Depends, Query
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_user
from app.db.session import get_db
from app.models.bond_meta import BondMeta
from app.models.position import Position
from app.models.transaction import Transaction
from app.models.user import User

router = APIRouter(prefix="/portfolio", tags=["portfolio"])


@router.get("/positions")
async def list_positions(db: AsyncSession = Depends(get_db), user: User = Depends(get_current_user)):
    res = await db.execute(select(Position).where(Position.user_id == user.id).order_by(Position.ticker))
    items = res.scalars().all()
    isins = [p.isin for p in items if p.isin]
    meta_res = await db.execute(select(BondMeta).where(BondMeta.isin.in_(isins))) if isins else None
    metas = {m.isin: m for m in (meta_res.scalars().all() if meta_res else [])}

    def kind_of(p: Position, m: BondMeta | None) -> str:
        k = (p.instrument_type or "").lower()
        if any(x in k for x in ("currency", "cash", "money")):
            return "cash"
        if any(x in k for x in ("etf", "fund", "pif")):
            return "etf"
        if "bond" in k or m is not None or (not k and p.isin):
            return "bond"
        return "other"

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
