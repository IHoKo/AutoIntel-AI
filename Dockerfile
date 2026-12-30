# The public site in one machine: PostgreSQL, the API (both private) and the pages.
FROM pgvector/pgvector:pg17
COPY --from=ghcr.io/astral-sh/uv:0.11 /uv /usr/local/bin/uv
ENV UV_PYTHON_INSTALL_DIR=/opt/python UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy
WORKDIR /app
RUN apt-get update && apt-get install -y --no-install-recommends ca-certificates libgl1 libglib2.0-0 \
    && rm -rf /var/lib/apt/lists/* && useradd --system --create-home app
COPY data/models data/models
COPY data/deploy/autointel.dump /opt/autointel.dump
COPY pyproject.toml uv.lock README.md ./
RUN uv sync --locked --no-dev --no-install-project --python 3.12
COPY data/index data/index
COPY . .
RUN rm -rf data/deploy && uv sync --locked --no-dev --python 3.12 && chmod -R a+rX /app /opt
ENV PATH=/app/.venv/bin:$PATH \
    DATABASE_URL=postgresql://web@127.0.0.1:5432/autointel \
    APP_LIMITS_FILE=app.public.yaml \
    AUTOINTEL_UI_HOST=0.0.0.0
ENTRYPOINT ["bash", "deploy/start.sh"]
