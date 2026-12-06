from __future__ import annotations

import asyncio
import logging
import re
from datetime import date, datetime, timedelta
from typing import Any, Optional

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.integrations.moex_client import MoexClient
from app.models.bond_meta import BondMeta
from app.models.coupon_schedule import CouponSchedule

logger = logging.getLogger(__name__)


def _to_float(v: Any) -> Optional[float]:
    try:
        if v is None or v == "":
            return None
        if isinstance(v, str):
            v = v.replace("\xa0", "").replace(" ", "").replace(",", ".")
        return float(v)
    except Exception:
        return None


def _to_int(v: Any) -> Optional[int]:
    f = _to_float(v)
    return int(f) if f is not None else None


def _to_date(v: Any) -> Optional[date]:
    if not v:
        return None
    s = str(v).strip()
    if s.startswith("0000-00-00"):
        return None
    for fmt in ("%Y-%m-%d", "%d.%m.%Y", "%Y-%m-%dT%H:%M:%S"):
        try:
            return datetime.strptime(s[:19], fmt).date()
        except Exception:
            continue
    try:
        return date.fromisoformat(s[:10])
    except Exception:
        return None


def _first(d: dict[str, Any], *names: str) -> Any:
    if not d:
        return None
    lower = {str(k).lower(): v for k, v in d.items()}
    for n in names:
        v = d.get(n)
        if v not in (None, ""):
            return v
        v = lower.get(n.lower())
        if v not in (None, ""):
            return v
    return None


def _per100_to_rub(value: Optional[float], face: Optional[float]) -> Optional[float]:
    """Котировки облигаций на MOEX — проценты от номинала; храним ₽ за штуку."""
    if value is None:
        return None
    if face and face > 0:
        return round(value * face / 100.0, 2)
    return round(value, 2)


def short_issuer(title: Optional[str]) -> Optional[str]:
    """Короткое имя эмитента: ООО "Газпром капитал" -> Газпром капитал, ПАО "..." -> внутреннее."""
    if not title:
        return None
    t = str(title).strip()
    if t.startswith("Министерство финансов"):
        return "Минфин России"
    quoted = re.findall(r'"([^"]+)"', t)
    if quoted:
        inner = max(quoted, key=len)
        if len(inner) > 2:
            return inner
    for prefix in (
        "Публичное акционерное общество ",
        "Общество с ограниченной ответственностью ",
        "Акционерное общество ",
        "Закрытое акционерное общество ",
    ):
        if t.startswith(prefix):
            return t[len(prefix):]
    return t


class MoexService:
    """Сеть — параллельно, запись в БД — строго последовательно (одна AsyncSession)."""

    def __init__(self, db: AsyncSession):
        self.db = db
        self.client = MoexClient()

    # ---------- fetch (network only) ----------
    async def _fetch(self, ref: str, alt: str | None = None, *, with_schedule: bool) -> dict[str, Any]:
        """ref — ключ (ISIN из портфеля), alt — запасной ключ (тикер/SECID)."""
        res = await self.client.resolve(ref)
        if not res and alt and alt != ref:
            res = await self.client.resolve(alt)
        if not res:
            return {"ref": ref, "found": False, "info": {}, "market": None, "coupons": [], "offers": []}

        secid = res["secid"]
        info = dict(res["info"] or {})

        # эмитент есть только в поисковой выдаче
        if not (info.get("EMITENT_TITLE") or info.get("EMITENT_INN")):
            issuer = await self.client.fill_issuer(secid, info.get("ISIN"))
            if issuer:
                info["EMITENT_TITLE"] = issuer.get("EMITENT_TITLE") or info.get("EMITENT_TITLE")
                info["EMITENT_INN"] = issuer.get("EMITENT_INN") or info.get("EMITENT_INN")
                info.setdefault("GROUP", issuer.get("GROUP"))

        market = await self.client.get_market(secid, res.get("boards"))
        coupons: list[dict[str, Any]] = []
        offers: list[str] = []
        if with_schedule:
            try:
                coupons = await self.client.get_bondization(secid, limit=500)
            except Exception as e:  # noqa: BLE001
                logger.warning("bondization failed for %s: %s", secid, e)
            try:
                offers = await self.client.get_offer_dates(secid)
            except Exception:
                offers = []

        return {
            "ref": ref,
            "found": True,
            "secid": secid,
            "info": info,
            "market": market,
            "coupons": coupons,
            "offers": offers,
        }

    # ---------- apply (DB, sequential) ----------
    async def enrich_many(
        self,
        refs: list[str] | list[dict[str, Any]],
        *,
        with_schedule: bool = True,
    ) -> dict[str, Any]:
        """refs: список ISIN/SECID или объектов {"ref": isin, "alt": ticker}."""
        items: list[tuple[str, str | None]] = []
        seen: set[str] = set()
        for r in refs:
            if isinstance(r, dict):
                ref, alt = r.get("ref"), r.get("alt")
            else:
                ref, alt = r, None
            if not ref or ref in seen:
                continue
            seen.add(ref)
            items.append((ref, alt))

        sem = asyncio.Semaphore(4)

        async def safe_fetch(ref: str, alt: str | None):
            async with sem:
                try:
                    return ref, await self._fetch(ref, alt, with_schedule=with_schedule), None
                except Exception as e:  # noqa: BLE001
                    logger.warning("moex fetch failed for %s: %s", ref, e)
                    return ref, None, str(e)

        fetched = await asyncio.gather(*(safe_fetch(r, a) for r, a in items))

        done: list[str] = []
        failed: list[dict[str, str]] = []
        not_found: list[str] = []
        for ref, data, err in fetched:
            if data is None:
                failed.append({"ref": ref, "error": err or "unknown"})
                continue
            if not data.get("found"):
                not_found.append(ref)
                continue
            try:
                await self._apply(data, with_schedule=with_schedule)
                done.append(ref)
            except Exception as e:  # noqa: BLE001
                logger.warning("moex apply failed for %s: %s", ref, e)
                failed.append({"ref": ref, "error": str(e)})
                try:
                    await self.db.rollback()
                except Exception:
                    pass
        return {"enriched": done, "failed": failed, "not_found": not_found}

    async def enrich_bond(self, isin_or_secid: str, *, with_schedule: bool = True) -> Optional[BondMeta]:
        data = await self._fetch(isin_or_secid, None, with_schedule=with_schedule)
        if not data.get("found"):
            return None
        return await self._apply(data, with_schedule=with_schedule)

    async def _apply(self, data: dict[str, Any], *, with_schedule: bool) -> BondMeta:
        ref = data["ref"]
        info = data.get("info") or {}
        market = data.get("market") or {}
        secid = data.get("secid") or _first(info, "SECID") or ref

        row = await self._get_or_create(ref)
        face = _to_float(_first(market, "FACEVALUE")) or _to_float(_first(info, "FACEVALUE")) or row.nominal or 1000.0
        parsed = self._parse_coupons(data.get("coupons") or [], face) if with_schedule else []

        if market:
            last = _to_float(_first(market, "LAST", "MARKETPRICE", "MARKETPRICE2", "PREVLEGALCLOSEPRICE", "PREVWAPRICE"))
            row.market_price = _per100_to_rub(last, face) if last else row.market_price
            acc = _to_float(_first(market, "ACCRUEDINT"))
            # НКД: на MOEX обычно в ₽, но встречаются аномальные значения — проверяем разумность
            if acc is not None and 0 <= acc <= max((row.coupon_value or 0) * 1.5, face * 0.02):
                row.aci = round(acc, 2)
            row.coupon_percent = _to_float(_first(market, "COUPONPERCENT")) or row.coupon_percent
            cv = _to_float(_first(market, "COUPONVALUE"))
            if cv is not None:
                row.coupon_value = cv
            row.coupon_period = _to_int(_first(market, "COUPONPERIOD")) or row.coupon_period
            row.next_coupon_date = _to_date(_first(market, "NEXTCOUPON")) or row.next_coupon_date
            row.maturity_date = _to_date(_first(market, "MATDATE", "MATURITYDATE")) or row.maturity_date
            offer = _to_date(_first(market, "OFFERDATE", "BUYBACKDATE", "CALLOPTIONDATE"))
            if offer:
                row.offer_date = offer
            ytm = _to_float(_first(market, "YIELD", "YIELDTOMATURITY", "YIELDATPREVWAPRICE", "EFFECTIVEYIELD"))
            if ytm is not None:
                row.ytm = ytm
            dur = _to_float(_first(market, "DURATION"))
            if dur is not None:
                row.duration = dur
            row.list_level = _to_int(_first(market, "LISTLEVEL")) or row.list_level
            row.trades_count = _to_int(_first(market, "NUMTRADES")) or row.trades_count
            row.traded_value = _to_float(_first(market, "VALTODAY", "VALTODAY_RUR", "VOLTODAY")) or row.traded_value

        row.secid = secid
        row.shortname = _first(info, "SHORTNAME", "NAME") or row.shortname
        if not row.emitent_title:
            row.emitent_title = short_issuer(_first(info, "EMITENT_TITLE", "ISSUERNAME", "EMITTER"))
        row.emitent_inn = _first(info, "EMITENT_INN", "INN") or row.emitent_inn
        if row.nominal is None:
            row.nominal = face
        if row.faceunit is None:
            row.faceunit = _first(market, "FACEUNIT") or _first(info, "FACEUNIT") or "RUB"
        if row.maturity_date is None:
            row.maturity_date = _to_date(_first(info, "MATDATE", "MATURITYDATE"))
        row.list_level = _to_int(_first(info, "LISTLEVEL")) or row.list_level

        group = str(_first(info, "GROUP", "GROUPNAME") or "").upper()
        row.is_ofz = group in ("OFZ_BOND", "OFZ") or bool(row.is_ofz) or "ОФЗ" in str(row.shortname or "").upper()

        if row.coupon_type is None:
            row.coupon_type = "fixed"

        # Даты/НКД из графика купонов (самый надёжный источник)
        if parsed:
            today = date.today()
            future = [p for p in parsed if p["pay"] >= today]
            if future:
                row.next_coupon_date = min(p["pay"] for p in future)
            aci = self._accrued_from_schedule(parsed, face, row.coupon_value)
            if aci is not None:
                row.aci = aci
            if row.coupon_period is None:
                starts = [(p["start"], p["pay"]) for p in parsed if p["start"]]
                if starts:
                    row.coupon_period = (max(p[1] for p in starts) - min(p[0] for p in starts)).days // max(len(starts), 1)

        row.updated_at = datetime.utcnow()
        await self.db.commit()
        await self.db.refresh(row)

        if with_schedule and parsed:
            try:
                await self._write_schedule(row, parsed, data.get("offers") or [])
            except Exception as e:  # noqa: BLE001
                logger.warning("coupon schedule failed for %s: %s", row.isin, e)
        return row

    # ---------- helpers ----------
    @staticmethod
    def _parse_coupons(rows: list[dict[str, Any]], face: float) -> list[dict[str, Any]]:
        """Строки bondization -> нормализованные купоны. VALUE на MOEX в ₽/шт,
        VALUE_RUB местами мусорный — проверяем разумность."""
        out: list[dict[str, Any]] = []
        for r in rows:
            pay = _to_date(_first(r, "COUPONDATE", "PAYBONDDATE", "PAYDATE", "PAYMENTDATE"))
            if not pay:
                continue
            record = _to_date(_first(r, "RECORDDATE", "ENDACCRUEDINTDATE", "REGISTRYDATE")) or (pay - timedelta(days=1))
            start = _to_date(_first(r, "STARTDATE", "STARTDATETIME", "STARTACCRUEDINTDATE"))
            pct = _to_float(_first(r, "VALUEPRC", "VALUEPCT"))
            value = _to_float(_first(r, "VALUE"))
            value_rub = _to_float(_first(r, "VALUE_RUB"))
            rub = None
            if value is not None and 0 < value <= face * 1.2:
                rub = round(value, 2)
            elif pct is not None:
                rub = round(pct * face / 100.0, 2)
            elif value_rub is not None and 0 < value_rub <= face * 1.2:
                rub = round(value_rub, 2)
            if rub is None:
                continue
            out.append({"pay": pay, "record": record, "start": start, "rub": rub, "pct": pct})
        out.sort(key=lambda x: x["pay"])
        return out

    @staticmethod
    def _accrued_from_schedule(parsed: list[dict[str, Any]], face: float, coupon_value: Optional[float]) -> Optional[float]:
        """НКД = доля текущего купона, накопленная с начала периода."""
        today = date.today()
        future = [p for p in parsed if p["pay"] >= today]
        past = [p for p in parsed if p["pay"] < today]
        if not future or not past:
            return None
        next_pay = future[0]["pay"]
        last_start = past[-1]["start"] or past[-1]["pay"]
        period = (next_pay - last_start).days
        if period <= 0:
            return None
        accrued_days = (today - last_start).days
        if accrued_days <= 0:
            return 0.0
        per_period = past[-1]["rub"] or coupon_value or 0
        aci = round(per_period * accrued_days / period, 2)
        if aci > face * 0.1:
            return None
        return aci

    async def _get_or_create(self, isin: str) -> BondMeta:
        res = await self.db.execute(select(BondMeta).where(BondMeta.isin == isin))
        row = res.scalar_one_or_none()
        if not row:
            row = BondMeta(isin=isin)
            self.db.add(row)
            await self.db.flush()
        return row

    async def _write_schedule(self, row: BondMeta, parsed: list[dict[str, Any]], offers: list[str]) -> int:
        today = date.today()

        # убрать будущие строки — они заменяются свежими данными MOEX
        await self.db.execute(
            delete(CouponSchedule).where(
                CouponSchedule.isin == row.isin, CouponSchedule.coupon_date >= today - timedelta(days=1)
            )
        )
        existing_res = await self.db.execute(
            select(CouponSchedule.coupon_date, CouponSchedule.record_date).where(CouponSchedule.isin == row.isin)
        )
        existing = {(r[0], r[1]) for r in existing_res.all()}

        added = 0
        for p in parsed:
            if p["pay"] < today - timedelta(days=1):
                continue
            if (p["pay"], p["record"]) in existing:
                continue
            self.db.add(CouponSchedule(
                isin=row.isin,
                coupon_date=p["pay"],
                record_date=p["record"],
                start_date=p["start"],
                value=p["rub"],
                valueprc=p["pct"],
                value_rub=p["rub"],
                faceunit=row.faceunit or "RUB",
            ))
            added += 1

        future_offers = [o for o in (_to_date(x) for x in offers) if o and o >= today]
        if future_offers:
            row.offer_date = min(future_offers)
        await self.db.commit()
        return added

    # ---------- compatibility ----------
    async def upsert_bond(self, isin_or_secid: str) -> Optional[BondMeta]:
        return await self.enrich_bond(isin_or_secid, with_schedule=False)


async def position_refs(db: AsyncSession, user_id: int) -> list[dict[str, Any]]:
    """Список ссылок для обогащения: {"ref": isin, "alt": ticker} из позиций пользователя."""
    from app.models.position import Position

    res = await db.execute(
        select(Position.isin, Position.ticker, Position.instrument_type).where(Position.user_id == user_id)
    )
    out: list[dict[str, Any]] = []
    for isin, ticker, instrument_type in res.all():
        kind = (instrument_type or "").lower()
        # деньги и фонды не обогащаем — это не облигации
        if any(x in kind for x in ("currency", "cash", "money", "etf", "fund", "pif")):
            continue
        ref = isin or ticker
        if not ref:
            continue
        out.append({"ref": ref, "alt": ticker if ticker and ticker != ref else None})
    return out


# не используется, оставлено для совместимости старых вызовов
async def db_refresh(db: AsyncSession, obj: Any) -> None:
    try:
        await db.refresh(obj)
    except Exception:
        pass
