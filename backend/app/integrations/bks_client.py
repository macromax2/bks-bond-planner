from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any, Optional

import httpx

from app.core.config import settings


class BksClient:
    def __init__(self, timeout: float = 20.0):
        self.timeout = timeout

    async def exchange_refresh_token(self, refresh_token: str) -> dict[str, Any]:
        data = {
            "client_id": "trade-api-read",
            "refresh_token": refresh_token,
            "grant_type": "refresh_token",
        }
        async with httpx.AsyncClient(timeout=self.timeout) as client:
            resp = await client.post(
                settings.bks_auth_url,
                data=data,
                headers={"Accept": "application/json", "Content-Type": "application/x-www-form-urlencoded"},
            )
            resp.raise_for_status()
            return resp.json()

    async def get_portfolio(self, access_token: str) -> list[dict[str, Any]]:
        async with httpx.AsyncClient(timeout=self.timeout) as client:
            resp = await client.get(
                settings.bks_portfolio_url,
                headers={"Authorization": f"Bearer {access_token}", "Accept": "application/json"},
            )
            resp.raise_for_status()
            data = resp.json()
            return data if isinstance(data, list) else data.get("data", data.get("portfolio", []))

    async def get_limits(self, access_token: str) -> dict[str, Any]:
        async with httpx.AsyncClient(timeout=self.timeout) as client:
            resp = await client.get(
                settings.bks_limits_url,
                headers={"Authorization": f"Bearer {access_token}", "Accept": "application/json"},
            )
            resp.raise_for_status()
            data = resp.json()
            return data if isinstance(data, dict) else {"raw": data}

    async def search_operations(self, access_token: str, body: dict[str, Any], page: int = 0, size: int = 50) -> dict[str, Any]:
        async with httpx.AsyncClient(timeout=self.timeout) as client:
            resp = await client.post(
                settings.bks_operations_url,
                params={"page": page, "size": size},
                json=body,
                headers={"Authorization": f"Bearer {access_token}", "Accept": "application/json"},
            )
            resp.raise_for_status()
            return resp.json()

    async def search_trades(self, access_token: str, body: dict[str, Any], page: int = 0, size: int = 50) -> dict[str, Any]:
        async with httpx.AsyncClient(timeout=self.timeout) as client:
            resp = await client.post(
                settings.bks_trades_url,
                params={"page": page, "size": size},
                json=body,
                headers={"Authorization": f"Bearer {access_token}", "Accept": "application/json"},
            )
            resp.raise_for_status()
            return resp.json()

    @staticmethod
    def access_expiry(expires_in: Optional[int]) -> Optional[datetime]:
        if not expires_in:
            return None
        return datetime.now(timezone.utc) + timedelta(seconds=int(expires_in))
