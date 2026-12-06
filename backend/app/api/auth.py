from __future__ import annotations

import secrets

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_user
from app.core.security import create_access_token, hash_password, verify_password
from app.db.session import get_db
from app.models.user import User
from app.schemas.auth import LoginRequest, RegisterRequest, TokenResponse, UserOut

router = APIRouter(prefix="/auth", tags=["auth"])


@router.post("/register", response_model=UserOut)
async def register(payload: RegisterRequest, db: AsyncSession = Depends(get_db)):
    existing = await db.execute(select(User).where(User.email == payload.email.lower()))
    if existing.scalar_one_or_none():
        raise HTTPException(status_code=400, detail="Email already registered")
    user = User(email=payload.email.lower(), password_hash=hash_password(payload.password))
    db.add(user)
    await db.commit()
    await db.refresh(user)
    return UserOut(id=user.id, email=user.email, is_active=user.is_active, has_bks_token=bool(user.bks_refresh_token_encrypted))


@router.post("/login", response_model=TokenResponse)
async def login(payload: LoginRequest, db: AsyncSession = Depends(get_db)):
    res = await db.execute(select(User).where(User.email == payload.email.lower()))
    user = res.scalar_one_or_none()
    if not user or not verify_password(payload.password, user.password_hash):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid credentials")
    return TokenResponse(access_token=create_access_token(user.id))


@router.post("/session", response_model=TokenResponse)
async def session(db: AsyncSession = Depends(get_db)):
    """Локальный доступ к личному кабинету (single-user режим).

    Приложение запускается на своём компьютере/в домашней сети и хранит один
    портфель. Берём владельца — пользователя с подключённым БКС; если токена ещё
    нет, первого активного пользователя; если база пустая — создаём владельца.
    """
    res = await db.execute(
        select(User)
        .where(User.bks_refresh_token_encrypted.is_not(None))
        .order_by(User.id)
    )
    user = res.scalars().first()
    if not user:
        res = await db.execute(select(User).where(User.is_active.is_(True)).order_by(User.id))
        user = res.scalars().first()
    if not user:
        user = User(
            email="owner@local",
            password_hash=hash_password(secrets.token_urlsafe(32)),
            is_active=True,
        )
        db.add(user)
        await db.commit()
        await db.refresh(user)
    return TokenResponse(access_token=create_access_token(user.id, expires_minutes=7 * 24 * 60))


@router.get("/me", response_model=UserOut)
async def me(current_user: User = Depends(get_current_user)):
    return UserOut(
        id=current_user.id,
        email=current_user.email,
        is_active=current_user.is_active,
        has_bks_token=bool(current_user.bks_refresh_token_encrypted),
    )
