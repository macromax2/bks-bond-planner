from __future__ import annotations

from apscheduler.schedulers.asyncio import AsyncIOScheduler

scheduler = AsyncIOScheduler()


def setup_scheduler():
    # MVP placeholder: add jobs for token refresh, portfolio sync, MOEX cache warmup
    # scheduler.add_job(...)
    return scheduler
