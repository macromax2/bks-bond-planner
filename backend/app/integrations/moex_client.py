from __future__ import annotations

from typing import Any

import httpx

from app.core.config import settings

UA = "BKS-Bond-Planner/1.0 (+local demo)"


class MoexClient:
    """Клиент MOEX ISS.

    Важные особенности API:
    * `/securities/{sec}.json` работает по SECID; по ISIN почти всегда пусто ->
      ISIN ищем через `/securities.json?q=`.
    * Котировки/ликвидность (NUMTRADES, VALTODAY, YIELD) удобно брать кросс-досочно:
      `/engines/stock/markets/bonds/securities/{secid}.json` (securities + marketdata).
    * График купонов: `/securities/{secid}/bondization.json` (блок `coupons`), с пейджингом
      через `coupons.cursor` (INDEX/TOTAL/PAGESIZE).
    """

    def __init__(self, timeout: float = 20.0):
        self.base = settings.moex_base_url.rstrip("/")
        self.timeout = timeout

    async def _get(self, path: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        async with httpx.AsyncClient(timeout=self.timeout, headers={"User-Agent": UA}) as client:
            resp = await client.get(f"{self.base}{path}", params=params)
            resp.raise_for_status()
            return resp.json()

    @staticmethod
    def _table(data: dict[str, Any], name: str) -> list[dict[str, Any]]:
        block = data.get(name) or {}
        cols = block.get("columns") or []
        rows = block.get("data") or []
        return [dict(zip(cols, r)) for r in rows]

    # ---------- resolve ----------
    async def resolve(self, ref: str) -> dict[str, Any] | None:
        """SECID + метаданные по SECID или ISIN. None — бумага не найдена."""
        info: dict[str, Any] = {}
        secid: str | None = None

        try:
            data = await self._get(f"/securities/{ref}.json", params={"iss.meta": "off"})
        except Exception:
            data = {}

        desc = self._table(data, "description")
        if desc:
            info = {row.get("name"): row.get("value") for row in desc if row.get("name")}
            secid = info.get("SECID") or info.get("secid")

        boards = self._table(data, "boards")
        if not secid and boards:
            traded = [b for b in boards if b.get("is_traded")]
            secid = (traded or boards)[0].get("secid")

        # фоллбэк: поиск по ISIN/тикеру
        if not secid:
            found = await self._search(ref)
            if not found:
                return None
            info = {**found, **info}
            secid = found.get("SECID")

        if not secid:
            return None
        info.setdefault("SECID", secid)
        return {"secid": secid, "info": info, "boards": boards}

    async def _search(self, query: str) -> dict[str, Any] | None:
        try:
            data = await self._get(
                "/securities.json", params={"q": query, "iss.meta": "off", "limit": 30}
            )
        except Exception:
            return None
        rows = self._table(data, "securities")
        q = str(query).upper().strip()
        for r in rows:
            if str(r.get("secid") or "").upper() == q or str(r.get("isin") or "").upper() == q:
                return {
                    "SECID": r.get("secid"),
                    "ISIN": r.get("isin"),
                    "SHORTNAME": r.get("shortname"),
                    "NAME": r.get("name"),
                    "EMITENT_TITLE": r.get("emitent_title"),
                    "EMITENT_INN": r.get("emitent_inn"),
                    "GROUP": r.get("group"),
                    "primary_boardid": r.get("primary_boardid"),
                }
        return None

    async def fill_issuer(self, secid: str, isin: str | None) -> dict[str, Any] | None:
        """Эмитент/ИНН есть только в поисковой выдаче (в description их нет)."""
        for ref in (isin, secid):
            if not ref:
                continue
            found = await self._search(ref)
            if found and (found.get("EMITENT_TITLE") or found.get("EMITENT_INN")):
                return found
        return None

    # ---------- market ----------
    async def get_market(self, secid: str, boards: list[dict[str, Any]] | None = None) -> dict[str, Any] | None:
        """Котировки + ликвидность. Сначала кросс-доска, затем конкретные доски."""
        merged = await self._market_crossboard(secid)
        if merged:
            return merged

        candidates: list[str] = []
        for b in boards or []:
            bid = b.get("boardid")
            if bid and b.get("is_traded"):
                candidates.append(bid)
        candidates += ["TQOB", "TQCB", "EQOB"]
        for board in dict.fromkeys(candidates):
            try:
                merged = await self._market_on_board(secid, board)
            except Exception:
                merged = None
            if merged:
                return merged
        return None

    async def _market_crossboard(self, secid: str) -> dict[str, Any] | None:
        try:
            data = await self._get(
                f"/engines/stock/markets/bonds/securities/{secid}.json", params={"iss.meta": "off"}
            )
        except Exception:
            return None
        return self._merge_market(data, secid)

    async def _market_on_board(self, secid: str, board: str) -> dict[str, Any] | None:
        data = await self._get(
            f"/engines/stock/markets/bonds/boards/{board}/securities/{secid}.json",
            params={"iss.meta": "off"},
        )
        return self._merge_market(data, secid)

    def _merge_market(self, data: dict[str, Any], secid: str) -> dict[str, Any] | None:
        sec_rows = self._table(data, "securities")
        md_rows = self._table(data, "marketdata")
        if not sec_rows and not md_rows:
            return None
        merged: dict[str, Any] = {}
        if sec_rows:
            merged.update(sec_rows[0])
        if md_rows:
            merged.update(md_rows[0])
        merged.setdefault("SECID", secid)
        return merged

    # ---------- coupon schedule ----------
    async def get_bondization(self, secid: str, limit: int = 500) -> list[dict[str, Any]]:
        """График купонов (блок `coupons`), с пейджингом."""
        out: list[dict[str, Any]] = []
        start = 0
        pages = 0
        while pages < 10:
            data = await self._get(
                f"/securities/{secid}/bondization.json",
                params={"iss.meta": "off", "limit": limit, "start": start},
            )
            rows = self._table(data, "coupons")
            if not rows:
                break
            out.extend(rows)
            cursor = self._table(data, "coupons.cursor")
            total = int(cursor[0].get("TOTAL") or 0) if cursor else 0
            pagesize = int(cursor[0].get("PAGESIZE") or 0) if cursor else 0
            pagesize = pagesize or len(rows) or limit
            start += pagesize
            if total and start >= total:
                break
            if len(rows) < pagesize:
                break
            pages += 1
        return out

    async def get_offer_dates(self, secid: str) -> list[str]:
        """Ближайшие оферты из блока offers (если есть)."""
        try:
            data = await self._get(
                f"/securities/{secid}/bondization.json", params={"iss.meta": "off", "limit": 100}
            )
        except Exception:
            return []
        rows = self._table(data, "offers")
        return [str(r.get("offerdate")) for r in rows if r.get("offerdate")]

    # ---------- legacy API ----------
    async def get_bond(self, isin_or_secid: str) -> dict[str, Any] | None:
        res = await self.resolve(isin_or_secid)
        return dict(res["info"]) if res else None

    async def get_bond_market(self, secid: str, board: str = "TQCB") -> dict[str, Any] | None:
        try:
            return await self._market_on_board(secid, board) or await self._market_crossboard(secid)
        except Exception:
            return None

    async def search_bonds(self, query: str) -> list[dict[str, Any]]:
        data = await self._get("/securities.json", params={"q": query, "iss.meta": "off", "limit": 20})
        return self._table(data, "securities")
