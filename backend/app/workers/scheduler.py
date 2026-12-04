from __future__ import annotations

import logging

from apscheduler.schedulers.asyncio import AsyncIOScheduler

from app.core.config import settings

logger = logging.getLogger(__name__)

scheduler = AsyncIOScheduler(timezone="Europe/Moscow")


async def _users_with_bks() -> list:
    from sqlalchemy import select

    from app.db.session import SessionLocal
    from app.models.user import User

    async with SessionLocal() as db:
        res = await db.execute(select(User).where(User.bks_refresh_token_encrypted.is_not(None)))
        return list(res.scalars().all())


async def bks_token_refresh_job() -> None:
    """Ежедневно обновлять BKS access token у всех подключённых пользователей."""
    from app.db.session import SessionLocal
    from app.services.bks_service import BksService

    users = await _users_with_bks()
    if not users:
        return
    ok = failed = 0
    async with SessionLocal() as db:
        svc = BksService(db)
        for u in users:
            try:
                await svc.refresh_token(u)
                ok += 1
            except Exception as e:  # noqa: BLE001
                failed += 1
                logger.warning("BKS token refresh failed for user %s: %s", u.id, e)
    logger.info("BKS token refresh: ok=%s failed=%s", ok, failed)


async def bks_sync_job() -> None:
    """Ежедневный синк: позиции, лимиты, сделки, операции + MOEX-обогащение."""
    from sqlalchemy import select

    from app.db.session import SessionLocal
    from app.models.position import Position
    from app.services.bks_service import BksService
    from app.services.moex_service import MoexService

    users = await _users_with_bks()
    if not users:
        return
    for u in users:
        try:
            async with SessionLocal() as db:
                report = await BksService(db).sync_all(u, days=7)
                res = await db.execute(
                    select(Position.isin).where(Position.user_id == u.id, Position.isin.is_not(None))
                )
                isins = sorted({r[0] for r in res.all() if r[0]})
                if isins:
                    enrich = await MoexService(db).enrich_many(isins, with_schedule=False)
                    report["enrichment"] = {"count": len(enrich["enriched"])}
            logger.info(
                "BKS sync user=%s positions=%s trades=%s ops=%s errors=%s",
                u.id,
                report.get("positions"),
                report.get("trades"),
                report.get("operations"),
                report.get("errors"),
            )
        except Exception as e:  # noqa: BLE001
            logger.warning("BKS sync failed for user %s: %s", u.id, e)


async def moex_enrich_job() -> None:
    """Ежедневно обновлять котировки и график купонов по всем известным ISIN."""
    from sqlalchemy import select

    from app.db.session import SessionLocal
    from app.models.bond_meta import BondMeta
    from app.services.moex_service import MoexService

    async with SessionLocal() as db:
        res = await db.execute(select(BondMeta.isin).limit(300))
        isins = [r[0] for r in res.all() if r[0]]
        if not isins:
            return
        result = await MoexService(db).enrich_many(isins, with_schedule=True)
        logger.info("MOEX enrich: ok=%s failed=%s", len(result["enriched"]), len(result["failed"]))


def setup_scheduler() -> AsyncIOScheduler:
    if not settings.enable_scheduler:
        logger.info("Scheduler disabled by ENABLE_SCHEDULER=false")
        return scheduler
    scheduler.add_job(bks_token_refresh_job, "cron", hour=4, minute=15, id="bks_token_refresh", replace_existing=True)
    scheduler.add_job(bks_sync_job, "cron", hour=5, minute=15, id="bks_sync", replace_existing=True)
    scheduler.add_job(moex_enrich_job, "cron", hour=6, minute=15, id="moex_enrich", replace_existing=True)
    # обновление котировок каждые 4 часа (торги MOEX)
    scheduler.add_job(moex_enrich_job, "interval", hours=4, id="moex_prices", replace_existing=True)
    return scheduler
