from __future__ import annotations

from typing import Optional

from pydantic import BaseModel, Field


class BksTokenRequest(BaseModel):
    refresh_token: str = Field(min_length=10)


class BksTokenStatus(BaseModel):
    connected: bool
    access_token_expires_at: Optional[str] = None
