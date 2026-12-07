from __future__ import annotations

import logging
from pathlib import Path

from alembic.config import Config
from alembic.script import ScriptDirectory
from sqlalchemy import inspect, text
from sqlalchemy.ext.asyncio import AsyncEngine

from alembic import command

logger = logging.getLogger(__name__)

BACKEND_DIR = Path(__file__).resolve().parents[2]


def alembic_config(connection=None) -> Config:
    cfg = Config(str(BACKEND_DIR / "alembic.ini"))
    cfg.set_main_option("script_location", str(BACKEND_DIR / "alembic"))
    if connection is not None:
        # документированный способ alembic передать живое соединение
        cfg.attributes["connection"] = connection
    return cfg


async def stamp_if_unversioned(engine: AsyncEngine) -> bool:
    """Существующая БД (создана create_all) -> проставить alembic_version=head.

    Новые БД создаются через `alembic upgrade head`; старые (local) — через
    create_all на старте, им нужен только штамп, чтобы будущие миграции применялись.
    """
    def has_version(conn) -> bool:
        return inspect(conn).has_table("alembic_version")

    async with engine.connect() as conn:
        versioned = await conn.run_sync(has_version)

    if versioned:
        return False

    async with engine.begin() as conn:
        def do_stamp(sync_conn) -> None:
            command.stamp(alembic_config(sync_conn), "head")

        await conn.run_sync(do_stamp)
    logger.info("alembic: stamped schema at head (DB was created via create_all)")
    return True


async def upgrade_head(engine: AsyncEngine) -> None:
    """Применить все миграции (используется в тестах/деплое)."""
    async with engine.begin() as conn:
        def do_upgrade(sync_conn) -> None:
            command.upgrade(alembic_config(sync_conn), "head")

        await conn.run_sync(do_upgrade)


def head_revision() -> str | None:
    return ScriptDirectory.from_config(alembic_config()).get_current_head()


async def applied_revision(engine: AsyncEngine) -> str | None:
    def has_version(conn) -> bool:
        return inspect(conn).has_table("alembic_version")

    async with engine.connect() as conn:
        if not await conn.run_sync(has_version):
            return None
        return await conn.scalar(text("SELECT version_num FROM alembic_version"))


async def is_behind_head(engine: AsyncEngine) -> bool:
    """Дешёвая проверка: нужно ли прогонять alembic на старте.

    Serverless-среда поднимает много инстансов; полный create_all + upgrade
    на каждом холодном старте создаёт лишние блокировки, поэтому миграции
    запускаются только когда версия схемы отстаёт от кода.
    """
    current = await applied_revision(engine)
    if current is None:
        return True
    return current != head_revision()

