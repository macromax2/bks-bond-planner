from __future__ import annotations

import json
from typing import Any, Optional

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_user
from app.db.session import get_db
from app.models.user import User

router = APIRouter(prefix="/settings", tags=["settings"])

DEFAULTS = {
    "max_issuer_share": 0.10,
    "target_monthly_coupon": 50000,
    "monthly_topup": 15000,
    "reinvest_coupons": True,
    "target_ofz_share": 0.60,
    "target_floater_share": 0.30,
    "ladder_target_qty": 50,
    "ladder_issuer_targets": {},
}


class SettingsOut(BaseModel):
    max_issuer_share: float = 0.10
    target_monthly_coupon: float = 50000
    monthly_topup: float = 15000
    reinvest_coupons: bool = True
    target_ofz_share: float = 0.60
    target_floater_share: float = 0.30
    ladder_target_qty: int = 50
    ladder_issuer_targets: dict = Field(default_factory=dict)


class SettingsUpdate(BaseModel):
    max_issuer_share: Optional[float] = Field(default=None, ge=0.01, le=1.0)
    target_monthly_coupon: Optional[float] = Field(default=None, ge=0)
    monthly_topup: Optional[float] = Field(default=None, ge=0)
    reinvest_coupons: Optional[bool] = None
    target_ofz_share: Optional[float] = Field(default=None, ge=0, le=1)
    target_floater_share: Optional[float] = Field(default=None, ge=0, le=1)
    ladder_target_qty: Optional[int] = Field(default=None, ge=1, le=1000)
    ladder_issuer_targets: Optional[dict] = None


def _load(user: User) -> dict[str, Any]:
    data = dict(DEFAULTS)
    if user.strategy_settings_json:
        try:
            data.update(json.loads(user.strategy_settings_json))
        except Exception:
            pass
    return data


@router.get("", response_model=SettingsOut)
async def get_settings(user: User = Depends(get_current_user)):
    return SettingsOut(**_load(user))


@router.put("", response_model=SettingsOut)
async def update_settings(payload: SettingsUpdate, db: AsyncSession = Depends(get_db), user: User = Depends(get_current_user)):
    data = _load(user)
    for k, v in payload.model_dump(exclude_none=True).items():
        data[k] = v
    user.strategy_settings_json = json.dumps(data)
    await db.commit()
    return SettingsOut(**data)
