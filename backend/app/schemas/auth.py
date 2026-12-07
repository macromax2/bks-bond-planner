from __future__ import annotations

from typing import Optional

from pydantic import BaseModel, EmailStr, Field


class RegisterRequest(BaseModel):
    email: EmailStr
    password: str = Field(min_length=8, max_length=128)


class LoginRequest(BaseModel):
    # не EmailStr: в существующей локальной БД могут быть адреса вида demo@bks.local
    email: str = Field(min_length=3, max_length=254)
    password: str


class AccountUpdate(BaseModel):
    current_password: str
    email: Optional[EmailStr] = None
    new_password: Optional[str] = Field(default=None, min_length=8, max_length=128)


class TokenResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"


class UserOut(BaseModel):
    id: int
    email: str
    is_active: bool
    has_bks_token: bool = False

    class Config:
        from_attributes = True
