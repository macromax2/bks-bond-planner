from __future__ import annotations

from fastapi import APIRouter, Depends
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.security import create_access_token
from app.db.session import get_db
from app.services.demo_service import DEMO_EMAIL, DEMO_PASSWORD, seed_demo_data

router = APIRouter(prefix="/demo", tags=["demo"])


@router.post("/login")
async def demo_login(reset: bool = False, db: AsyncSession = Depends(get_db)):
    """Демо-вход. По умолчанию портфель НЕ пересоздаётся (reset=true — сбросить к демо-набору)."""
    user = await seed_demo_data(db, reset_positions=reset)
    return {
        "access_token": create_access_token(user.id, expires_minutes=7 * 24 * 60),
        "token_type": "bearer",
        "demo": True,
        "email": DEMO_EMAIL,
        "password": DEMO_PASSWORD,
    }
