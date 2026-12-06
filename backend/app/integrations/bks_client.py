from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any, Optional

import httpx

from app.core.config import settings


def _error_detail(resp: httpx.Response) -> str:
    """Достаём человекочитаемую причину из ответа BKS/Keycloak."""
    try:
        body = resp.json()
    except Exception:
        return (resp.text or "").strip()[:300] or "без описания"
    if isinstance(body, dict):
        for key in ("error_description", "message", "detail", "error"):
            value = body.get(key)
            if value:
                return str(value)
        return str(body)[:300]
    return str(body)[:300]


def _raise_for_status(resp: httpx.Response) -> None:
    if resp.status_code < 400:
        return
    detail = _error_detail(resp)
    if resp.status_code in (401, 403):
        detail = f"токен БКС отклонён ({resp.status_code}): {detail}"
    raise ValueError(f"BKS API {resp.status_code}: {detail}")


class BksClient:
    def __init__(self, timeout: float = 40.0):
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
            _raise_for_status(resp)
            return resp.json()

    async def get_portfolio(self, access_token: str) -> list[dict[str, Any]]:
        async with httpx.AsyncClient(timeout=self.timeout) as client:
            resp = await client.get(
                settings.bks_portfolio_url,
                headers={"Authorization": f"Bearer {access_token}", "Accept": "application/json"},
            )
            _raise_for_status(resp)
            data = resp.json()
            return data if isinstance(data, list) else data.get("data", data.get("portfolio", []))

    async def get_limits(self, access_token: str) -> dict[str, Any]:
        async with httpx.AsyncClient(timeout=self.timeout) as client:
            resp = await client.get(
                settings.bks_limits_url,
                headers={"Authorization": f"Bearer {access_token}", "Accept": "application/json"},
            )
            _raise_for_status(resp)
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
            _raise_for_status(resp)
            return resp.json()

    async def search_trades(self, access_token: str, body: dict[str, Any], page: int = 0, size: int = 50) -> dict[str, Any]:
        async with httpx.AsyncClient(timeout=self.timeout) as client:
            resp = await client.post(
                settings.bks_trades_url,
                params={"page": page, "size": size},
                json=body,
                headers={"Authorization": f"Bearer {access_token}", "Accept": "application/json"},
            )
            _raise_for_status(resp)
            return resp.json()

    @staticmethod
    def access_expiry(expires_in: Optional[int]) -> Optional[datetime]:
        if not expires_in:
            return None
        return datetime.now(timezone.utc) + timedelta(seconds=int(expires_in))
