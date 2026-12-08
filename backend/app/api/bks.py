from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Query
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
        raise HTTPException(status_code=400, detail=f"Не удалось подключить токен БКС: {e}") from e
    return BksTokenStatus(
        connected=True,
        access_token_expires_at=user.bks_access_token_expires_at.isoformat() if user.bks_access_token_expires_at else None,
    )


@router.get("/status", response_model=BksTokenStatus)
async def bks_status(user: User = Depends(get_current_user)):
    return BksTokenStatus(
        connected=bool(user.bks_refresh_token_encrypted),
        access_token_expires_at=user.bks_access_token_expires_at.isoformat() if user.bks_access_token_expires_at else None,
    )


@router.post("/sync")
async def sync_bks(
    days: int = Query(365, ge=1, le=1825),
    enrich: bool = Query(
        False, description="Сразу обогатить новые ISIN через MOEX ISS (может занять до минуты)"
    ),
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """Полный синк: portfolio+limits -> positions, trades+operations -> transactions, затем MOEX-обогащение.

    По умолчанию без MOEX: на serverless-хостинге синк + обогащение не укладываются
    в лимит времени функции. Обогащение выполняется отдельным /api/portfolio/enrich
    (порциями, с прогрессом) из интерфейса.
    """
    service = BksService(db)
    try:
        result = await service.sync_all(user, days=days)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    except Exception as e:  # noqa: BLE001
        raise HTTPException(status_code=400, detail=f"Ошибка синхронизации БКС: {e}") from e

    if enrich:
        from app.services.moex_service import MoexService, position_refs

        refs = await position_refs(db, user.id)
        if refs:
            moex = MoexService(db)
            try:
                result["enrichment"] = await moex.enrich_many(refs[:8], with_schedule=True)
            except Exception as e:  # noqa: BLE001
                result["errors"].append(f"enrichment: {e}")

    return {"ok": not result.get("errors"), **result}


@router.get("/limits")
async def bks_limits(db: AsyncSession = Depends(get_db), user: User = Depends(get_current_user)):
    service = BksService(db)
    try:
        return await service.get_limits(user)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    except Exception as e:  # noqa: BLE001
        raise HTTPException(status_code=400, detail=f"Не удалось получить лимиты БКС: {e}") from e
