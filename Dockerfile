FROM ghcr.io/astral-sh/uv:python3.12-bookworm-slim AS deps
WORKDIR /srv
ENV UV_LINK_MODE=copy UV_PYTHON_DOWNLOADS=never PATH=/srv/.venv/bin:$PATH PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
COPY pyproject.toml uv.lock ./
RUN --mount=type=cache,target=/root/.cache/uv uv sync --frozen --no-default-groups --no-install-project
RUN useradd -u 10001 -m shuban && mkdir -p data/private data/admin-static && chown -R shuban data

FROM deps AS bge
RUN --mount=type=cache,target=/root/.cache/uv uv sync --frozen --no-default-groups --group inference --no-install-project
COPY manage.py ./
COPY reader reader
COPY shuban shuban
USER shuban
CMD ["python", "manage.py", "bge", "--host", "0.0.0.0", "--device", "cpu"]

FROM deps AS app
COPY manage.py ./
COPY reader reader
COPY shuban shuban
USER shuban
CMD ["gunicorn", "shuban.wsgi:application", "--bind=0.0.0.0:8000", "--workers=2", "--threads=4", "--timeout=120"]
