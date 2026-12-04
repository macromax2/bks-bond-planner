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
    return [
        {
            "id": p.id,
            "account": p.account,
            "ticker": p.ticker,
            "isin": p.isin,
            "class_code": p.class_code,
            "exchange": p.exchange,
            "instrument_type": p.instrument_type,
            "quantity": p.quantity,
            "average_price": p.average_price,
            "current_price": p.current_price,
            "currency": p.currency,
            "snapshot_at": p.snapshot_at.isoformat() if p.snapshot_at else None,
        }
        for p in items
    ]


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
    limit_isin: int = Query(50, ge=1, le=200),
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """Обогащение MOEX ISS по ISIN/тикерам из портфеля: котировки/НКД/YTM/ликвидность + график купонов."""
    from app.services.moex_service import MoexService, position_refs

    refs = await position_refs(db, user.id)
    if not refs:
        return {"enriched": [], "failed": [], "not_found": [], "message": "В портфеле нет бумаг для обогащения"}
    refs = refs[:limit_isin]

    svc = MoexService(db)
    result = await svc.enrich_many(refs, with_schedule=with_schedule)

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
                updated += 1
        await db.commit()
        result["positions_price_updated"] = updated
    return result
