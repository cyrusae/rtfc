# rtfc: the Discord approval bot. One process: HTTP API for callers plus the
# Discord gateway connection (see src/rtfc/app.py).
FROM python:3.13-slim

COPY --from=ghcr.io/astral-sh/uv:0.11 /uv /usr/local/bin/uv
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy UV_PYTHON_DOWNLOADS=never \
    PYTHONUNBUFFERED=1 PATH="/app/.venv/bin:$PATH"

WORKDIR /app
# Dependencies first, so code edits reuse this layer from the builder's cache.
COPY pyproject.toml uv.lock README.md ./
RUN uv sync --frozen --no-dev --no-install-project
COPY src ./src
RUN uv sync --frozen --no-dev

RUN useradd --uid 1000 --no-create-home rtfc
USER 1000
EXPOSE 8000

CMD ["uvicorn", "rtfc.app:create_app", "--factory", "--host", "0.0.0.0", "--port", "8000"]
