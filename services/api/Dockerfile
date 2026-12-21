FROM python:3.12-slim AS build
RUN pip install --no-cache-dir uv==0.11.6
WORKDIR /app
COPY pyproject.toml uv.lock ./
RUN uv sync --locked --no-dev --compile-bytecode --python-preference only-system

FROM python:3.12-slim
RUN useradd --uid 10001 --no-create-home samvadah && install -d -o samvadah /data/audio
WORKDIR /app
COPY --from=build /app/.venv .venv
COPY alembic.ini ./
COPY alembic alembic
COPY app app
ENV PATH=/app/.venv/bin:$PATH PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1
USER samvadah
EXPOSE 8000
HEALTHCHECK --interval=10s --timeout=5s --start-period=30s --retries=6 \
  CMD ["python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/api/health', timeout=4)"]
# One process only: live interviews and rate limits are held in memory.
CMD ["sh", "-c", "alembic upgrade head && exec uvicorn app.main:create_app --factory --host 0.0.0.0 --port 8000"]
