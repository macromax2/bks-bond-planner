from __future__ import annotations

from app.core.config import Settings


def test_postgres_url_from_neon_is_normalized():
    s = Settings(database_url="postgresql://u:p@ep-x.eu-central-1.aws.neon.tech/neondb?sslmode=require")
    assert s.database_url.startswith("postgresql+asyncpg://")
    assert "ssl=require" in s.database_url
    assert "sslmode=" not in s.database_url


def test_sqlite_url_is_untouched():
    url = "sqlite+aiosqlite:///./data/app.db"
    assert Settings(database_url=url).database_url == url
