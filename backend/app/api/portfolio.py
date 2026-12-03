from __future__ import annotations

from fastapi import APIRouter, Depends
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_user
from app.db.session import get_db
from app.models.position import Position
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
