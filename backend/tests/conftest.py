from __future__ import annotations

import os
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

BACKEND = Path(__file__).resolve().parents[1]
TEST_DB = BACKEND / "data" / "test_app.db"

# переменные окружения — ДО импорта приложения
os.environ["DATABASE_URL"] = f"sqlite+aiosqlite:///{TEST_DB}"
os.environ["ENABLE_SCHEDULER"] = "false"
os.environ["APP_ENV"] = "testing"


@pytest.fixture(scope="session")
def client() -> TestClient:
    if TEST_DB.exists():
        TEST_DB.unlink()
    from app.main import app  # noqa: WPS433

    with TestClient(app) as c:
        yield c
    if TEST_DB.exists():
        TEST_DB.unlink()


@pytest.fixture(scope="session")
def auth_token(client: TestClient) -> str:
    from app.services.sample_data import SAMPLE_EMAIL, SAMPLE_PASSWORD

    r = client.post("/api/auth/login", json={"email": SAMPLE_EMAIL, "password": SAMPLE_PASSWORD})
    assert r.status_code == 200, r.text
    return r.json()["access_token"]


@pytest.fixture(scope="session")
def auth(auth_token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {auth_token}"}
