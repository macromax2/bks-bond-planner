from __future__ import annotations

import base64
import json
import logging
from datetime import datetime, timedelta, timezone
from typing import Any, Optional

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.security import decrypt_secret, encrypt_secret
from app.integrations.bks_client import BksClient
from app.models.position import Position
from app.models.transaction import Transaction
from app.models.user import User

logger = logging.getLogger(__name__)

LIST_KEYS = ("items", "content", "data", "trades", "operations", "results", "records", "list", "rows")


def _rows(payload: Any) -> list[dict[str, Any]]:
    """Достаём список записей из ответа BKS любого разумного вида."""
    if isinstance(payload, list):
        return [r for r in payload if isinstance(r, dict)]
    if isinstance(payload, dict):
        for k in LIST_KEYS:
            v = payload.get(k)
            if isinstance(v, list):
                return [r for r in v if isinstance(r, dict)]
        # вложенные объекты: {"data": {"items": [...]}} и т.п.
        for v in payload.values():
            if isinstance(v, dict):
                inner = _rows(v)
                if inner:
                    return inner
        # объект с единственным списочным значением
        for v in payload.values():
            if isinstance(v, list) and v and isinstance(v[0], dict):
                return v
    return []


def _pick(item: dict[str, Any], *names: str) -> Any:
    for n in names:
        if n in item and item[n] not in (None, ""):
            return item[n]
    # case-insensitive fallback
    lower = {str(k).lower(): v for k, v in item.items()}
    for n in names:
        v = lower.get(n.lower())
        if v not in (None, ""):
            return v
    return None


def _to_float(v: Any) -> Optional[float]:
    if v is None or v == "":
        return None
    if isinstance(v, str):
        v = v.replace("\xa0", "").replace(" ", "").replace(",", ".")
    try:
        return float(v)
    except Exception:
        return None


TERM_PRIORITY = ("T1", "T2", "T365", "T0")


def _is_money_row(item: dict[str, Any]) -> bool:
    kind = str(_pick(item, "instrumentType", "type", "upperType") or "").lower()
    return kind in ("currency", "cash", "money", "moneylimit")


def _select_term_snapshot(rows: list[dict[str, Any]]) -> dict[str, Any]:
    """Из повторов одной бумаги (T0/T1/T2/T365) выбрать один снимок.

    T+1 — ближайший расчёт: бумаги уже зачислены, сделка учтена в деньгах.
    Такой снимок совпадает с балансом в кабинете БКС.
    """
    if len(rows) == 1:
        return rows[0]
    by_term: dict[str, dict[str, Any]] = {}
    for row in rows:
        term = str(_pick(row, "term", "termType") or "").upper()
        if term:
            by_term[term] = row
    for term in TERM_PRIORITY:
        if term in by_term:
            return by_term[term]
    for row in rows:
        qty = _to_float(_pick(row, "quantity", "qty", "balance")) or 0.0
        if qty:
            return row
    return rows[0]


def _to_dt(v: Any) -> Optional[datetime]:
    if not v:
        return None
    s = str(v).strip()
    for fmt in ("%Y-%m-%dT%H:%M:%S%z", "%Y-%m-%dT%H:%M:%S", "%Y-%m-%d %H:%M:%S",
                "%Y-%m-%d", "%d.%m.%Y %H:%M:%S", "%d.%m.%Y"):
        try:
            dt = datetime.strptime(s[:26] if "%z" not in fmt else s, fmt)
            return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
        except Exception:
            continue
    # ISO with timezone offset like +03:00
    try:
        dt = datetime.fromisoformat(s)
        return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
    except Exception:
        return None


def _err(e: Exception) -> str:
    """Текст ошибки даже для исключений с пустым str() (например, ReadTimeout)."""
    return str(e) or e.__class__.__name__


def _kind_from_operation(op_type: str) -> str:
    t = (op_type or "").lower()
    if "coupon" in t or "купон" in t:
        return "coupon"
    if "dividend" in t or "дивиденд" in t:
        return "dividend"
    if any(x in t for x in ("repayment", "payingoff", "amort", "погашен")):
        # full repayment vs partial amortization
        return "amortization" if "part" in t or "частич" in t else "amortization"
    if any(x in t for x in ("buy", "sell", "trade", "покуп", "продаж")):
        return "trade"
    return "other"


def token_hint(token: str) -> str:
    """Подсказка по refresh token без раскрытия самого токена (JWT-claims)."""
    token = (token or "").strip().strip('"').strip("'")
    parts = token.split(".")
    if len(parts) < 2:
        return "Это не похоже на refresh token: ожидается JWT из кабинета БКС (Трейд API)."
    try:
        raw = parts[1] + "=" * (-len(parts[1]) % 4)
        payload = json.loads(base64.urlsafe_b64decode(raw.encode()).decode())
    except Exception:
        return "Токен не читается как JWT — проверьте, что refresh token скопирован целиком."
    now = int(datetime.now(timezone.utc).timestamp())
    exp = payload.get("exp")
    if isinstance(exp, (int, float)) and exp < now:
        return f"Refresh token истёк {datetime.fromtimestamp(exp, timezone.utc):%d.%m.%Y} — получите новый в кабинете БКС."
    azp = payload.get("azp") or payload.get("client_id")
    if azp and azp not in ("trade-api-read", "trade-api-write"):
        return f"Токен выдан для client_id={azp}, а нужен trade-api-read."
    typ = str(payload.get("typ") or "")
    if typ and typ.lower() != "refresh":
        return f"Похоже, вставлен {typ}-токен (access), а нужен refresh token."
    return "Формат токена корректный — возможно, он отозван или скопирован не полностью."

class BksService:
    def __init__(self, db: AsyncSession):
        self.db = db
        self.client = BksClient()

    # ---------- auth ----------
    async def connect(self, user: User, refresh_token: str) -> dict[str, Any]:
        token = (refresh_token or "").strip().strip('"').strip("'")
        try:
            token_data = await self.client.exchange_refresh_token(token)
        except Exception as e:  # noqa: BLE001
            raise ValueError(f"БКС не принял токен: {e}. {token_hint(token)}") from e
        access = token_data.get("access_token")
        if not access:
            raise ValueError("БКС не вернул access_token — попробуйте позже")
        user.bks_refresh_token_encrypted = encrypt_secret(token)
        user.bks_access_token_encrypted = encrypt_secret(access)
        user.bks_access_token_expires_at = self.client.access_expiry(token_data.get("expires_in"))
        await self.db.commit()
        return token_data

    async def _get_access_token(self, user: User) -> str:
        if not user.bks_refresh_token_encrypted:
            raise ValueError("Токен БКС не подключён: вставьте refresh token и нажмите «Подключить»")
        now = datetime.now(timezone.utc)
        if user.bks_access_token_encrypted and user.bks_access_token_expires_at:
            exp = user.bks_access_token_expires_at
            if exp.tzinfo is None:
                exp = exp.replace(tzinfo=timezone.utc)
            if exp > now:
                return decrypt_secret(user.bks_access_token_encrypted)
        refresh = decrypt_secret(user.bks_refresh_token_encrypted)
        try:
            token_data = await self.client.exchange_refresh_token(refresh)
        except Exception as e:  # noqa: BLE001
            raise ValueError(f"Не удалось обновить токен БКС: {e}. {token_hint(refresh)}") from e
        access = token_data.get("access_token")
        if not access:
            raise ValueError("БКС не вернул access_token — попробуйте позже")
        user.bks_access_token_encrypted = encrypt_secret(access)
        user.bks_access_token_expires_at = self.client.access_expiry(token_data.get("expires_in"))
        if token_data.get("refresh_token"):
            user.bks_refresh_token_encrypted = encrypt_secret(token_data["refresh_token"])
        await self.db.commit()
        return access

    # ---------- sync ----------
    async def sync_all(
        self,
        user: User,
        *,
        days: int = 365,
        include_trades: bool = True,
        include_operations: bool = True,
    ) -> dict[str, Any]:
        """Полный синк: позиции, лимиты, сделки и операции -> positions/transactions."""
        access = await self._get_access_token(user)
        report: dict[str, Any] = {"errors": []}

        # 1) позиции + лимиты
        try:
            portfolio = await self.client.get_portfolio(access)
            report["positions"] = await self._save_positions(user, portfolio)
            report["portfolio_raw_count"] = len(portfolio)
        except Exception as e:  # noqa: BLE001
            logger.exception("portfolio sync failed")
            report["errors"].append(f"portfolio: {_err(e)}")

        try:
            report["limits"] = await self.client.get_limits(access)
        except Exception as e:  # noqa: BLE001
            logger.exception("limits failed")
            report["errors"].append(f"limits: {_err(e)}")
            report["limits"] = None

        # BKS требует ISO с миллисекундами и таймзоной: yyyy-MM-dd'T'HH:mm:ss.SSSX
        start = (datetime.now(timezone.utc) - timedelta(days=days)).strftime("%Y-%m-%dT00:00:00.000Z")
        end = (datetime.now(timezone.utc) + timedelta(days=1)).strftime("%Y-%m-%dT23:59:59.999Z")

        # 2) сделки -> transactions(kind=trade)
        if include_trades:
            try:
                payload = await self.client.search_trades(
                    access, {"startDateTime": start, "endDateTime": end}, page=0, size=1000
                )
                report["trades"] = await self._save_trades(user, _rows(payload))
            except Exception as e:  # noqa: BLE001
                logger.exception("trades sync failed")
                report["errors"].append(f"trades: {_err(e)}")

        # 3) операции (купоны/амортизация/дивиденды) -> transactions
        if include_operations:
            try:
                payload = await self.client.search_operations(
                    access, {"startDateTime": start, "endDateTime": end}, page=0, size=1000
                )
                report["operations"] = await self._save_operations(user, _rows(payload))
            except Exception as e:  # noqa: BLE001
                logger.exception("operations sync failed")
                report["errors"].append(f"operations: {_err(e)}")

        await self.db.commit()
        report["synced_at"] = datetime.now(timezone.utc).isoformat()
        return report

    async def sync_portfolio(self, user: User) -> dict[str, Any]:
        """Совместимость: только позиции+лимиты."""
        access = await self._get_access_token(user)
        portfolio = await self.client.get_portfolio(access)
        limits = await self.client.get_limits(access)
        n = await self._save_positions(user, portfolio)
        await self.db.commit()
        return {"positions": n, "limits": limits, "raw_count": len(portfolio)}

    async def _save_positions(self, user: User, portfolio: list[dict[str, Any]]) -> int:
        await self.db.execute(delete(Position).where(Position.user_id == user.id))

        # БКС отдаёт одну и ту же бумагу несколько раз — по срокам расчётов
        # (T0/T1/T2/T365). Это не разные позиции, а снимки одного и того же
        # счёта на разные даты. Берём один снимок (T+1 — ближайший расчёт),
        # иначе баланс завышается в 3–4 раза.
        grouped: dict[tuple[str, str], list[dict[str, Any]]] = {}
        for item in portfolio:
            ticker = _pick(item, "ticker", "symbol", "secid", "baseAssetTicker")
            if not ticker:
                continue
            account = str(_pick(item, "account", "agreementNumber", "accountNumber") or "")
            grouped.setdefault((account, str(ticker)), []).append(item)

        count = 0
        for (_, ticker), rows in grouped.items():
            item = _select_term_snapshot(rows)
            qty = _to_float(_pick(item, "quantity", "qty", "balance")) or 0.0
            instrument_type = _pick(item, "instrumentType", "type", "upperType")
            is_money = _is_money_row(item)
            current_price = _to_float(_pick(item, "currentPrice", "price"))
            accrued = _to_float(_pick(item, "accruedIncome")) or 0.0
            current_value = _to_float(
                _pick(item, "currentValueRub", "currentValue", "balanceValueRub", "balanceValue")
            )
            if current_value is None and current_price is not None:
                current_value = round((current_price + accrued) * qty, 2)
            if qty == 0 and not current_value and not is_money:
                continue

            isin = _pick(item, "isin", "ISIN")
            # BKS portfolio не всегда отдаёт ISIN. Для облигаций тикер на MOEX —
            # это ISIN (TQCB) либо SECID (TQOB/ОФЗ); обогащение MOEX ключует
            # bonds_meta тем же значением, поэтому используем тикер как ключ.
            if not isin and instrument_type and "bond" in str(instrument_type).lower():
                isin = str(ticker)

            self.db.add(
                Position(
                    user_id=user.id,
                    account=_pick(item, "account", "agreementNumber", "accountNumber"),
                    ticker=str(ticker),
                    isin=isin,
                    class_code=_pick(item, "classCode", "class_code"),
                    exchange=_pick(item, "exchange"),
                    instrument_type=instrument_type,
                    name=_pick(item, "displayName", "name", "shortName"),
                    quantity=qty,
                    average_price=_to_float(_pick(item, "averagePrice", "balancePrice", "avgPrice")),
                    current_price=current_price,
                    accrued_income=accrued,
                    current_value=current_value,
                    currency=_pick(item, "currency", "faceunit"),
                )
            )
            count += 1
        return count

    async def _existing_external_ids(self, user: User) -> set[str]:
        res = await self.db.execute(
            select(Transaction.external_id).where(
                Transaction.user_id == user.id, Transaction.external_id.is_not(None)
            )
        )
        return {str(r[0]) for r in res.all() if r[0]}

    async def _save_trades(self, user: User, rows: list[dict[str, Any]]) -> dict[str, int]:
        existing = await self._existing_external_ids(user)
        created = skipped = 0
        for item in rows:
            num = _pick(item, "tradeNum", "tradeNumber", "tradeNo", "id", "number")
            ticker = _pick(item, "ticker", "security", "symbol", "secid", "baseAssetTicker")
            occurred = _to_dt(_pick(item, "tradeDate", "tradeDateTime", "date", "dateTime", "created"))
            amount = _to_float(_pick(item, "amount", "value", "total", "sum"))
            price = _to_float(_pick(item, "price", "tradePrice"))
            qty = _to_float(_pick(item, "quantity", "volume", "qty", "faceValue"))
            ext = str(num) if num else _fallback_ext("trade", ticker, occurred, amount)
            if ext in existing:
                skipped += 1
                continue
            side = str(_pick(item, "side", "direction", "tradeType", "action") or "")
            created += 1
            existing.add(ext)
            self.db.add(
                Transaction(
                    user_id=user.id,
                    external_id=ext,
                    kind="trade",
                    operation_type=side or None,
                    ticker=str(ticker) if ticker else None,
                    isin=_pick(item, "isin", "ISIN", "securityIsin"),
                    quantity=qty,
                    amount=amount if amount is not None else (
                        round(price * qty, 2) if (price is not None and qty is not None) else None
                    ),
                    currency=_pick(item, "currency"),
                    occurred_at=occurred,
                    description=f"{side or 'trade'} {ticker or ''} {qty or ''} @ {price or ''}".strip(),
                    raw_json=_safe_json(item),
                )
            )
        return {"created": created, "skipped": skipped, "total": len(rows)}

    async def _save_operations(self, user: User, rows: list[dict[str, Any]]) -> dict[str, int]:
        existing = await self._existing_external_ids(user)
        created = skipped = 0
        for item in rows:
            op_type = str(_pick(item, "operationType", "type", "operation", "name") or "")
            lower = op_type.lower()
            # пропускаем чисто биржевые сделки в операциях — их пишут trades
            if any(x in lower for x in ("buy", "sell", "trade", "покупка", "продажа")):
                continue
            oid = _pick(item, "id", "operationId", "operationNum", "number")
            ticker = _pick(item, "ticker", "security", "symbol", "secid")
            occurred = _to_dt(_pick(item, "date", "operationDate", "dateTime", "created", "execDate"))
            amount = _to_float(_pick(item, "amount", "value", "sum", "payment"))
            ext = str(oid) if oid else _fallback_ext("op", op_type or ticker, occurred, amount)
            if ext in existing:
                skipped += 1
                continue
            created += 1
            existing.add(ext)
            self.db.add(
                Transaction(
                    user_id=user.id,
                    external_id=ext,
                    kind=_kind_from_operation(op_type),
                    operation_type=op_type or None,
                    ticker=str(ticker) if ticker else None,
                    isin=_pick(item, "isin", "ISIN", "securityIsin"),
                    quantity=_to_float(_pick(item, "quantity", "faceValue", "qty")),
                    amount=amount,
                    currency=_pick(item, "currency"),
                    occurred_at=occurred,
                    description=str(_pick(item, "description", "comment", "name") or op_type),
                    raw_json=_safe_json(item),
                )
            )
        return {"created": created, "skipped": skipped, "total": len(rows)}

    async def get_limits(self, user: User) -> dict[str, Any]:
        access = await self._get_access_token(user)
        return await self.client.get_limits(access)

    async def refresh_token(self, user: User) -> None:
        await self._get_access_token(user)


def _fallback_ext(kind: str, a: Any, dt: Optional[datetime], amount: Optional[float]) -> str:
    import hashlib

    base = f"{kind}|{a}|{dt.isoformat() if dt else ''}|{amount if amount is not None else ''}"
    return hashlib.sha1(base.encode("utf-8")).hexdigest()[:32]


def _safe_json(obj: Any) -> Optional[str]:
    try:
        return json.dumps(obj, ensure_ascii=False, default=str)
    except Exception:
        return None
