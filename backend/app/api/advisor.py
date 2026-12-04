from __future__ import annotations

import json
from typing import Dict

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_user
from app.db.session import get_db
from app.models.user import User
from app.services.advisor_service import (
    get_recommendations,
    goal_calculator,
    investment_plan,
    strategy_ladder,
)

router = APIRouter(prefix="/advisor", tags=["advisor"])


@router.get("/recommendations")
async def recommendations(db: AsyncSession = Depends(get_db), user: User = Depends(get_current_user)):
    return await get_recommendations(db, user)


@router.get("/goal")
async def goal(
    target_monthly_coupon: float = Query(..., ge=0),
    assumed_ytm: float = Query(14.0, gt=0, le=100),
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
):
    return await goal_calculator(db, user, target_monthly_coupon=target_monthly_coupon, assumed_ytm=assumed_ytm)


class LadderRequest(BaseModel):
    issuer_targets: Dict[str, int] = {}


@router.get("/plan")
async def plan(
    target_monthly_coupon: float = Query(..., ge=0),
    assumed_ytm: float = Query(14.0, gt=0, le=100),
    horizon_months: int = Query(12, ge=1, le=120),
    monthly_contribution: float = Query(0.0, ge=0),
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
):
    return await investment_plan(
        db, user,
        target_monthly_coupon=target_monthly_coupon,
        assumed_ytm=assumed_ytm,
        horizon_months=horizon_months,
        monthly_contribution=monthly_contribution,
    )


@router.post("/ladder")
async def ladder(payload: LadderRequest, db: AsyncSession = Depends(get_db), user: User = Depends(get_current_user)):
    # persist targets
    data = {}
    if user.strategy_settings_json:
        try:
            data = json.loads(user.strategy_settings_json)
        except Exception:
            data = {}
    data["ladder_issuer_targets"] = {k:int(v) for k,v in (payload.issuer_targets or {}).items()}
    user.strategy_settings_json = json.dumps(data)
    await db.commit()
    await db.refresh(user)
    return await strategy_ladder(db, user, issuer_targets=payload.issuer_targets)
