# syntax=docker/dockerfile:1
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1
WORKDIR /app
RUN --mount=from=ghcr.io/astral-sh/uv:0.11.15,source=/uv,target=/bin/uv \
    --mount=type=bind,source=pyproject.toml,target=/app/pyproject.toml \
    --mount=type=bind,source=uv.lock,target=/app/uv.lock \
    uv sync --locked --no-dev --no-install-project --no-python-downloads --no-cache \
    && mkdir articles reports \
    && chown 10001:10001 articles reports

ENV PATH="/app/.venv/bin:$PATH"
COPY main.py scraper.py sync.py gemini.py chat.py web.py system_prompt.txt ./
COPY static/ static/
USER 10001:10001
CMD ["python", "main.py"]
