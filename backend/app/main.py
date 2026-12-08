import asyncio
import logging
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from sqlalchemy import text

import app.models  # noqa: F401
from app.api import advisor, auth, bks, dashboard, portfolio
from app.api import settings as settings_api
from app.core.config import settings
from app.db.base import Base
from app.db.session import SessionLocal, engine

logger = logging.getLogger(__name__)

# Serverless: несколько холодных стартов могут одновременно создавать таблицы.
# Блокировка Postgres сериализует инициализацию схемы.
SCHEMA_LOCK_ID = 748120395


async def _schema_exists() -> bool:
    from sqlalchemy import inspect

    async with engine.connect() as conn:
        return await conn.run_sync(lambda sync_conn: inspect(sync_conn).has_table("users"))


async def _init_schema() -> None:
    """Создать/обновить схему. Все ошибки подавляются вызывающим кодом.

    Neon может «просыпаться» несколько секунд после простоя, а холодный старт
    серверless-функции обязан отвечать. Поэтому попытки повторяются, а исключение
    наружу уходит только после всех неудач.
    """
    is_postgres = settings.database_url.startswith("postgresql")

    from app.db.migrations import (
        applied_revision,
        head_revision,
        stamp_if_unversioned,
        upgrade_head,
    )

    fresh_db = not await _schema_exists()
    current_revision = None if fresh_db else await applied_revision(engine)
    needs_init = fresh_db or current_revision is None
    needs_upgrade = not needs_init and current_revision != head_revision()

    if not (needs_init or needs_upgrade):
        return

    lock_conn = None
    if is_postgres:
        lock_conn = await engine.connect()
        await lock_conn.execute(
            text("SELECT pg_advisory_lock(:lock_id)"), {"lock_id": SCHEMA_LOCK_ID}
        )
        await lock_conn.commit()
    try:
        if needs_init:
            # create_all(checkfirst) досоздаёт недостающие таблицы,
            # затем фиксируем версию схемы, чтобы дальше работали миграции.
            async with engine.begin() as conn:
                await conn.run_sync(Base.metadata.create_all)
            await stamp_if_unversioned(engine)
        else:
            await upgrade_head(engine)
    except Exception:  # noqa: BLE001
        logger.exception("schema init failed (tables may still be created via create_all)")
    finally:
        if lock_conn is not None:
            try:
                await lock_conn.execute(
                    text("SELECT pg_advisory_unlock(:lock_id)"), {"lock_id": SCHEMA_LOCK_ID}
                )
                await lock_conn.commit()
            finally:
                await lock_conn.close()


async def _init_schema_with_retries() -> None:
    """Несколько попыток: первое подключение к «спящей» базе может не пройти."""
    for attempt in range(3):
        try:
            await _init_schema()
            return
        except Exception as e:  # noqa: BLE001
            logger.warning("schema init attempt %d failed: %s", attempt + 1, e)
            if attempt == 2:
                logger.exception("schema init failed — приложение стартует без готовой схемы")
                return
            await asyncio.sleep(1.5 * (attempt + 1))


@asynccontextmanager
async def lifespan(_: FastAPI):
    if settings.database_url.startswith("sqlite"):
        settings.data_dir  # noqa: B018 — ensure data dir exists (только для SQLite)

    # Ни одна ошибка на старте не должна ронять функцию: иначе /api/health
    # отдаёт 500 и страница показывает «Нет связи с сервером».
    await _init_schema_with_retries()

    if settings.app_env == "testing":
        # тестовый портфель: только для pytest, в рабочем приложении не используется
        from app.services.sample_data import seed_sample_data

        try:
            async with SessionLocal() as session:
                await seed_sample_data(session)
        except Exception:  # noqa: BLE001
            logger.exception("sample data seeding failed")
            raise

    from app.workers.scheduler import setup_scheduler

    sched = setup_scheduler()
    if settings.enable_scheduler:
        sched.start()
    yield
    if settings.enable_scheduler:
        try:
            sched.shutdown(wait=False)
        except Exception:  # noqa: BLE001
            pass


app = FastAPI(title=settings.app_name, lifespan=lifespan)
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origins,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(auth.router, prefix="/api")
app.include_router(bks.router, prefix="/api")
app.include_router(portfolio.router, prefix="/api")
app.include_router(dashboard.router, prefix="/api")
app.include_router(settings_api.router, prefix="/api")
app.include_router(advisor.router, prefix="/api")

STATIC_DIR = Path(__file__).resolve().parent / "static"


@app.get("/api/health")
async def health():
    return {"status": "ok", "app": settings.app_name}


@app.get("/")
async def index():
    index_file = STATIC_DIR / "index.html"
    if index_file.exists():
        return FileResponse(index_file)
    return {"status": "ok", "app": settings.app_name, "hint": "static index not found"}
