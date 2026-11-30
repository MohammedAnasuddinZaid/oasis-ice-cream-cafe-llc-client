FROM python:3.12-slim

WORKDIR /app
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1

COPY pyproject.toml README.md ./
COPY backend ./backend
COPY data ./data
COPY alembic.ini ./
COPY .env.example ./

RUN pip install --no-cache-dir --upgrade pip && pip install --no-cache-dir -e ".[postgres]"

EXPOSE 8000
CMD ["sh", "-c", "alembic upgrade head && uvicorn backend.app.main:app --host 0.0.0.0 --port ${PORT:-8000}"]
