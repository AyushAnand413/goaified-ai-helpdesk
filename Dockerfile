FROM python:3.12-slim
COPY --from=ghcr.io/astral-sh/uv:0.11.8 /uv /usr/local/bin/uv
WORKDIR /app
ENV UV_FROZEN=1 UV_NO_CACHE=1 PYTHONUNBUFFERED=1 HF_HUB_DISABLE_XET=1
COPY pyproject.toml uv.lock ./
RUN uv sync --frozen
COPY app/ app/
COPY data/policies/ data/policies/
COPY db/ db/
COPY scripts/ scripts/
COPY tests/ tests/
CMD ["uv","run","uvicorn","app.main:create_app","--factory","--host","0.0.0.0","--port","8000","--no-access-log"]
