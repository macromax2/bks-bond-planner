from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_user
from app.db.session import get_db
from app.models.user import User
from app.schemas.bks import BksTokenRequest, BksTokenStatus
from app.services.bks_service import BksService

router = APIRouter(prefix="/bks", tags=["bks"])


@router.post("/connect", response_model=BksTokenStatus)
async def connect_bks(payload: BksTokenRequest, db: AsyncSession = Depends(get_db), user: User = Depends(get_current_user)):
    service = BksService(db)
    try:
        await service.connect(user, payload.refresh_token.strip())
    except Exception as e:  # noqa: BLE001
        raise HTTPException(status_code=400, detail=f"BKS connection failed: {e}") from e
    return BksTokenStatus(connected=True, access_token_expires_at=user.bks_access_token_expires_at.isoformat() if user.bks_access_token_expires_at else None)


@router.get("/status", response_model=BksTokenStatus)
async def bks_status(user: User = Depends(get_current_user)):
    return BksTokenStatus(
        connected=bool(user.bks_refresh_token_encrypted),
        access_token_expires_at=user.bks_access_token_expires_at.isoformat() if user.bks_access_token_expires_at else None,
    )


@router.post("/sync")
async def sync_bks(db: AsyncSession = Depends(get_db), user: User = Depends(get_current_user)):
    service = BksService(db)
    try:
        result = await service.sync_portfolio(user)
    except Exception as e:  # noqa: BLE001
        raise HTTPException(status_code=400, detail=f"BKS sync failed: {e}") from e
    return {"ok": True, **result}
