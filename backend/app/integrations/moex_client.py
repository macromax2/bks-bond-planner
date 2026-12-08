from __future__ import annotations

import logging
import tempfile
from pathlib import Path
from typing import Any

import certifi
import httpx

from app.core.config import settings

logger = logging.getLogger(__name__)

UA = "BKS-Bond-Planner/1.0 (+https://github.com/macromax2/bks-bond-planner)"

# MOEX ISS отдаёт сертификат от Russian Trusted Sub CA (Минцифры). Этот корень
# есть в доверенных на macOS/Windows, но его нет в стандартном наборе Python на
# хостинге (Vercel/Render), поэтому добавляем его к certifi вручную.
_RUSSIAN_CA = Path(__file__).resolve().parent / "certs" / "russian_trusted_ca.pem"
_ca_bundle_path: str | None = None


def _russian_ca_pem() -> bytes:
    if _RUSSIAN_CA.exists():
        return _RUSSIAN_CA.read_bytes()
    # файл может не попасть в serverless-бандл — есть вшитая копия
    from app.integrations.moex_ca import RUSSIAN_TRUSTED_CA_PEM

    return RUSSIAN_TRUSTED_CA_PEM.encode("utf-8")


def ca_bundle() -> str | bool:
    """certifi + Russian Trusted CA в одном файле (собирается один раз)."""
    global _ca_bundle_path
    if _ca_bundle_path and Path(_ca_bundle_path).exists():
        return _ca_bundle_path
    try:
        bundle = Path(tempfile.gettempdir()) / "bks_moex_ca_bundle.pem"
        bundle.write_bytes(Path(certifi.where()).read_bytes() + b"\n" + _russian_ca_pem() + b"\n")
        _ca_bundle_path = str(bundle)
        return _ca_bundle_path
    except Exception:  # noqa: BLE001
        logger.warning("не удалось собрать CA-bundle для MOEX", exc_info=True)
        return True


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
        # одно соединение на все запросы: без этого каждый запрос = новый TLS-handshake
        self._client: httpx.AsyncClient | None = None

    def _http(self) -> httpx.AsyncClient:
        if self._client is None or self._client.is_closed:
            self._client = httpx.AsyncClient(
                timeout=self.timeout,
                headers={"User-Agent": UA},
                verify=ca_bundle(),
                limits=httpx.Limits(max_connections=20, max_keepalive_connections=20),
            )
        return self._client

    async def aclose(self) -> None:
        if self._client is not None and not self._client.is_closed:
            await self._client.aclose()
        self._client = None

    async def _get(self, path: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        try:
            resp = await self._http().get(f"{self.base}{path}", params=params)
            resp.raise_for_status()
            return resp.json()
        except Exception as e:  # noqa: BLE001 — диагностика: на хостинге MOEX может быть недоступен
            logger.warning("MOEX request failed: %s %s -> %s: %s", self.base, path, type(e).__name__, e)
            raise

    @staticmethod
    def _table(data: dict[str, Any], name: str) -> list[dict[str, Any]]:
        block = data.get(name) or {}
        cols = block.get("columns") or []
        rows = block.get("data") or []
        return [dict(zip(cols, r)) for r in rows]

    # ---------- resolve ----------
    async def resolve(self, ref: str) -> dict[str, Any] | None:
        """SECID + метаданные по SECID или ISIN. None — бумага не найдена.

        Порядок: сначала поиск (/securities.json?q=) — он за один запрос отдаёт
        SECID, ISIN, короткое имя и эмитента; только если не нашлось, читаем
        карточку бумаги. Так на хостинге вдвое меньше запросов к MOEX.

        Сетевые ошибки не превращаются в «не найдено»: если MOEX недоступен
        (например, с зарубежного хостинга), наверх уходит исходное исключение.
        """
        info: dict[str, Any] = {}
        secid: str | None = None    # noqa: F841 — заполняется ниже
        first_error: Exception | None = None

        try:
            found = await self._search(ref)
        except Exception as e:  # noqa: BLE001
            found = None
            first_error = e

        data: dict[str, Any] = {}
        boards: list[dict[str, Any]] = []

        if found:
            info = dict(found)
            secid = found.get("SECID")
        else:
            try:
                data = await self._get(f"/securities/{ref}.json", params={"iss.meta": "off"})
            except Exception:
                if first_error is not None:
                    raise first_error
                raise

            desc = self._table(data, "description")
            if desc:
                info = {row.get("name"): row.get("value") for row in desc if row.get("name")}
                secid = info.get("SECID") or info.get("secid")

            boards = self._table(data, "boards")
            if not secid and boards:
                traded = [b for b in boards if b.get("is_traded")]
                secid = (traded or boards)[0].get("secid")

        if not secid:
            return None
        info.setdefault("SECID", secid)
        return {"secid": secid, "info": info, "boards": boards}

    async def _search(self, query: str) -> dict[str, Any] | None:
        data = await self._get(
            "/securities.json", params={"q": query, "iss.meta": "off", "limit": 30}
        )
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

    async def get_schedule(self, secid: str, limit: int = 500) -> tuple[list[dict[str, Any]], list[str]]:
        """Купоны и оферты одним запросом (bondization отдаёт оба блока)."""
        data = await self._get(
            f"/securities/{secid}/bondization.json",
            params={"iss.meta": "off", "limit": limit},
        )
        coupons = self._table(data, "coupons")
        offers = [str(r.get("offerdate")) for r in self._table(data, "offers") if r.get("offerdate")]

        cursor = self._table(data, "coupons.cursor")
        total = int(cursor[0].get("TOTAL") or 0) if cursor else 0
        start = len(coupons)
        pages = 0
        while total and start < total and pages < 10:
            data = await self._get(
                f"/securities/{secid}/bondization.json",
                params={"iss.meta": "off", "limit": limit, "start": start},
            )
            rows = self._table(data, "coupons")
            if not rows:
                break
            coupons.extend(rows)
            start += len(rows)
            pages += 1
        return coupons, offers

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
