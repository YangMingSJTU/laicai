FROM node:24.14.0-alpine AS frontend
WORKDIR /frontend
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci
COPY frontend/ ./
RUN npm run build

FROM python:3.12-slim AS backend
COPY --from=ghcr.io/astral-sh/uv:0.12.15 /uv /uvx /bin/
WORKDIR /app/backend
ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PYTHON_DOWNLOADS=never \
    PATH="/app/backend/.venv/bin:$PATH" \
    LAICAI_STATIC_DIR=/app/frontend/dist
COPY backend/pyproject.toml backend/uv.lock ./
RUN uv sync --locked --no-dev --no-install-project
COPY backend/src/ ./src/
COPY backend/migrations/ ./migrations/
COPY backend/alembic.ini ./
RUN uv sync --locked --no-dev \
    && useradd --create-home --uid 10001 laicai
COPY --from=frontend /frontend/dist /app/frontend/dist
USER laicai
EXPOSE 8000
CMD ["python", "-m", "laicai.server", "--host", "0.0.0.0", "--port", "8000"]
