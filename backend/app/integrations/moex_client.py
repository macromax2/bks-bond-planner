from __future__ import annotations

from datetime import date
from typing import Any

import httpx

from app.core.config import settings


class MoexClient:
    def __init__(self, timeout: float = 20.0):
        self.base = settings.moex_base_url.rstrip("/")
        self.timeout = timeout

    async def _get(self, path: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        async with httpx.AsyncClient(timeout=self.timeout) as client:
            resp = await client.get(f"{self.base}{path}", params=params)
            resp.raise_for_status()
            return resp.json()

    @staticmethod
    def _table(data: dict[str, Any], name: str) -> list[dict[str, Any]]:
        block = data.get(name) or {}
        cols = block.get("columns") or []
        rows = block.get("data") or []
        return [dict(zip(cols, r)) for r in rows]

    async def get_bond(self, isin_or_secid: str) -> dict[str, Any] | None:
        # Try securities endpoint; MOEX ISS structure: /securities/{sec}.json
        data = await self._get(f"/securities/{isin_or_secid}.json")
        desc = self._table(data, "description")
        boards = self._table(data, "boards")
        # also try marketdata/ securities for bond-specific fields
        sec_info = {row.get("name"): row.get("value") for row in desc if row.get("name")}
        sec_info["_boards"] = boards
        return sec_info or None

    async def get_bond_market(self, secid: str, board: str = "TQCB") -> dict[str, Any] | None:
        path = f"/engines/stock/markets/bonds/boards/{board}/securities/{secid}.json"
        data = await self._get(path)
        securities = self._table(data, "securities")
        marketdata = self._table(data, "marketdata")
        merged = {}
        if securities:
            merged.update(securities[0])
        if marketdata:
            merged.update(marketdata[0])
        return merged or None

    async def get_bondization(self, isin_or_secid: str, limit: int = 100) -> list[dict[str, Any]]:
        # bondization endpoint - can be under /statistics/... or /securities/... depending on MOEX; try both
        paths = [
            f"/statistics/engines/stock/markets/bonds/bondization/{isin_or_secid}.json",
            f"/securities/{isin_or_secid}/bondization.json",
        ]
        last_err = None
        for path in paths:
            try:
                data = await self._get(path, params={"limit": limit, "iss.meta": "off"})
                # typical block names: coupons, amortizations, offers
                for key in ("coupons", "amortizations", "bondization"):
                    if key in data:
                        rows = self._table(data, key)
                        if rows:
                            return rows
                # fallback: first table-like block
                for k, v in data.items():
                    if isinstance(v, dict) and "columns" in v and "data" in v:
                        rows = self._table(data, k)
                        if rows:
                            return rows
            except Exception as e:  # noqa: BLE001
                last_err = e
        if last_err:
            raise last_err
        return []

    async def search_bonds(self, query: str) -> list[dict[str, Any]]:
        data = await self._get("/securities.json", params={"q": query, "is_trading": 1, "limit": 20})
        return self._table(data, "securities")
