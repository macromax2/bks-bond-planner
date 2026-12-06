import logging
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse

import app.models  # noqa: F401
from app.api import advisor, auth, bks, dashboard, portfolio
from app.api import settings as settings_api
from app.core.config import settings
from app.db.base import Base
from app.db.session import SessionLocal, engine

logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(_: FastAPI):
    settings.data_dir  # noqa: B018 — ensure data dir exists
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    try:
        from app.db.migrations import stamp_if_unversioned, upgrade_head

        stamped = await stamp_if_unversioned(engine)
        if not stamped:
            # существующая БД: применяем новые миграции (новые колонки positions и т.п.)
            await upgrade_head(engine)
    except Exception:  # noqa: BLE001
        logger.exception("alembic upgrade failed (schema still created via create_all)")

    if settings.app_env == "testing":
        # тестовый портфель: только для pytest, в рабочем приложении не используется
        from app.services.sample_data import seed_sample_data

        async with SessionLocal() as session:
            await seed_sample_data(session)

    from app.workers.scheduler import setup_scheduler

    sched = setup_scheduler()
    sched.start()
    yield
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
