.PHONY: setup lint typecheck test migrate seed demo run

setup:
	python -m venv .venv
	.\\.venv\\Scripts\\python.exe -m pip install -e ".[dev]"

lint:
	.\\.venv\\Scripts\\python.exe -m ruff check .

typecheck:
	.\\.venv\\Scripts\\python.exe -m mypy backend

test:
	.\\.venv\\Scripts\\python.exe -m pytest

migrate:
	.\\.venv\\Scripts\\python.exe -m alembic upgrade head

seed:
	.\\.venv\\Scripts\\python.exe -m backend.app.cli seed

demo:
	.\\.venv\\Scripts\\python.exe -m backend.app.cli demo

run:
	.\\.venv\\Scripts\\python.exe -m uvicorn backend.app.main:app --reload
