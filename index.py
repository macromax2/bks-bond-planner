"""Точка входа для Vercel: FastAPI-приложение лежит в backend/.

Vercel ищет index.py/app.py в корне и загружает переменную `app`.
Файл называется index.py, чтобы не конфликтовать с пакетом `app` из backend/.
Локальный запуск по-прежнему: `uvicorn app.main:app` из backend/.
"""

from __future__ import annotations

import sys
from pathlib import Path

BACKEND = Path(__file__).resolve().parent / "backend"
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from app.main import app  # noqa: E402,F401
