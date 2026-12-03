from __future__ import annotations

from datetime import datetime
from typing import Any, Optional

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.integrations.moex_client import MoexClient
from app.models.bond_meta import BondMeta


class MoexService:
    def __init__(self, db: AsyncSession):
        self.db = db
        self.client = MoexClient()

    async def upsert_bond(self, isin_or_secid: str) -> Optional[BondMeta]:
        info = await self.client.get_bond(isin_or_secid)
        if not info:
            return None
        secid = info.get("SECID") or isin_or_secid
        isin = info.get("ISIN") or isin_or_secid
        market = None
        try:
            market = await self.client.get_bond_market(secid)
        except Exception:
            market = None

        res = await self.db.execute(select(BondMeta).where(BondMeta.isin == isin))
        row = res.scalar_one_or_none()
        if not row:
            row = BondMeta(isin=isin)
            self.db.add(row)

        row.secid = secid
        row.shortname = (market or {}).get("SHORTNAME") or info.get("SHORTNAME")
        row.emitent_title = info.get("EMITENT_TITLE") or info.get("ISSUERNAME")
        row.emitent_inn = info.get("EMITENT_INN")
        row.nominal = _to_float((market or {}).get("FACEVALUE") or info.get("FACEVALUE"))
        row.faceunit = (market or {}).get("FACEUNIT") or info.get("FACEUNIT")
        row.market_price = _to_float((market or {}).get("LAST") or (market or {}).get("MARKETPRICE"))
        row.aci = _to_float((market or {}).get("ACCRUEDINT") or info.get("ACCRUEDINT"))
        row.coupon_percent = _to_float((market or {}).get("COUPONPERCENT") or info.get("COUPONPERCENT"))
        row.coupon_value = _to_float((market or {}).get("COUPONVALUE") or info.get("COUPONVALUE"))
        row.coupon_period = _to_int((market or {}).get("COUPONPERIOD") or info.get("COUPONPERIOD"))
        row.next_coupon_date = _to_date((market or {}).get("NEXTCOUPON") or info.get("NEXTCOUPON"))
        row.maturity_date = _to_date((market or {}).get("MATDATE") or info.get("MATDATE"))
        row.offer_date = _to_date((market or {}).get("OFFERDATE") or info.get("OFFERDATE"))
        row.ytm = _to_float((market or {}).get("YIELD") or (market or {}).get("YIELDTOMATURITY"))
        row.duration = _to_float((market or {}).get("DURATION"))
        row.list_level = _to_int((market or {}).get("LISTLEVEL") or info.get("LISTLEVEL"))
        row.is_ofz = str(info.get("GROUP") or "").upper() == "OFZ_BOND" or "ОФЗ" in str(row.shortname or "").upper()
        row.raw_json = None
        row.updated_at = datetime.utcnow()
        await self.db.commit()
        await db_refresh(self.db, row)
        return row


def _to_float(v: Any):
    try:
        if v is None or v == "":
            return None
        return float(v)
    except Exception:
        return None


def _to_int(v: Any):
    try:
        if v is None or v == "":
            return None
        return int(float(v))
    except Exception:
        return None


def _to_date(v: Any):
    if not v:
        return None
    try:
        return datetime.strptime(str(v)[:10], "%Y-%m-%d").date()
    except Exception:
        return None


async def db_refresh(db: AsyncSession, obj: Any):
    try:
        await db.refresh(obj)
    except Exception:
        pass
