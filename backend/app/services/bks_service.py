from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Optional

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.security import decrypt_secret, encrypt_secret
from app.integrations.bks_client import BksClient
from app.models.position import Position
from app.models.user import User


class BksService:
    def __init__(self, db: AsyncSession):
        self.db = db
        self.client = BksClient()

    async def connect(self, user: User, refresh_token: str) -> dict[str, Any]:
        token_data = await self.client.exchange_refresh_token(refresh_token)
        access = token_data.get("access_token")
        if not access:
            raise ValueError("BKS did not return access_token")
        user.bks_refresh_token_encrypted = encrypt_secret(refresh_token)
        user.bks_access_token_encrypted = encrypt_secret(access)
        user.bks_access_token_expires_at = self.client.access_expiry(token_data.get("expires_in"))
        await self.db.commit()
        return token_data

    async def _get_access_token(self, user: User) -> str:
        if not user.bks_refresh_token_encrypted:
            raise ValueError("BKS token not connected")
        now = datetime.now(timezone.utc)
        if user.bks_access_token_encrypted and user.bks_access_token_expires_at:
            exp = user.bks_access_token_expires_at
            if exp.tzinfo is None:
                exp = exp.replace(tzinfo=timezone.utc)
            if exp > now:
                return decrypt_secret(user.bks_access_token_encrypted)
        refresh = decrypt_secret(user.bks_refresh_token_encrypted)
        token_data = await self.client.exchange_refresh_token(refresh)
        access = token_data.get("access_token")
        if not access:
            raise ValueError("BKS did not return access_token")
        user.bks_access_token_encrypted = encrypt_secret(access)
        user.bks_access_token_expires_at = self.client.access_expiry(token_data.get("expires_in"))
        # some providers rotate refresh token
        if token_data.get("refresh_token"):
            user.bks_refresh_token_encrypted = encrypt_secret(token_data["refresh_token"])
        await self.db.commit()
        return access

    async def sync_portfolio(self, user: User) -> dict[str, Any]:
        access = await self._get_access_token(user)
        portfolio = await self.client.get_portfolio(access)
        limits = await self.client.get_limits(access)

        # Replace snapshot for simplicity in MVP
        await self.db.execute(delete(Position).where(Position.user_id == user.id))

        positions: list[Position] = []
        for item in portfolio:
            # BKS portfolio shape may vary; map defensively
            ticker = item.get("ticker") or item.get("symbol") or item.get("secid")
            if not ticker:
                continue
            qty = item.get("quantity") or item.get("qty") or item.get("balance") or 0
            try:
                qty = float(qty)
            except Exception:
                qty = 0
            pos = Position(
                user_id=user.id,
                account=item.get("account") or item.get("agreementNumber"),
                ticker=str(ticker),
                isin=item.get("isin") or item.get("ISIN"),
                class_code=item.get("classCode") or item.get("class_code"),
                exchange=item.get("exchange"),
                instrument_type=item.get("instrumentType") or item.get("type"),
                quantity=qty,
                average_price=_to_float(item.get("averagePrice") or item.get("balancePrice")),
                current_price=_to_float(item.get("currentPrice")),
                currency=item.get("currency") or item.get("faceunit"),
            )
            self.db.add(pos)
            positions.append(pos)

        await self.db.commit()
        return {"positions": len(positions), "limits": limits, "raw_count": len(portfolio)}

    async def get_limits(self, user: User) -> dict[str, Any]:
        access = await self._get_access_token(user)
        return await self.client.get_limits(access)


def _to_float(v: Any) -> Optional[float]:
    if v is None or v == "":
        return None
    try:
        return float(v)
    except Exception:
        return None
