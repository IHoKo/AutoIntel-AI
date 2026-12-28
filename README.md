# AutoIntel-AI

Evidence-backed vehicle reliability intelligence from public NHTSA data. Early development: see the [data check](docs/data-check.md).

## Setup

Requires [uv](https://docs.astral.sh/uv/), which installs the right Python version, and Docker.

```sh
uv sync
cp .env.example .env
docker compose up -d --wait db
uv run alembic upgrade head
```

## Load data

With NHTSA files in a dated folder such as `data/raw/2026-12-27`:

```sh
uv run autointel ingest              # all four sources
uv run autointel ingest complaints   # or just one
uv run autointel documents           # download TSB PDFs and extract their text
```

## Checks

The tests need the database running. They use their own `autointel_test` database, which is recreated each time.

```sh
uv run ruff check .
uv run ruff format --check .
uv run mypy
uv run pytest
```
