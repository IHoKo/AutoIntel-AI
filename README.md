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
uv run autointel index               # split text into passages and embed them
uv run autointel search "brake pedal feels soft"
uv run autointel ask "How does Ford fix a flickering SYNC 3 screen?"
```

`search` and `ask` recognise makes, models and model years in the question, combine meaning with keywords, search official sources separately from complaints, and leave out bulletins that have a findable replacement. Add `--baseline` for the simple search kept for comparison. `uv run autointel evaluate-search` scores both on `evaluation/search.yaml`.

`ask` answers only from the passages it finds. Each claim carries quotes, and code checks that every quote appears in its source. Claims without a valid quote are removed, and if none are left it says the evidence is missing. The check shows that a quote is real, not that it proves the claim.

Embedding, search and `ask` need `OPENAI_API_KEY` in `.env`. Embedding sends NHTSA's public text, with phone numbers, emails and full VINs masked in complaints, to OpenAI. `search` and `ask` also send your question. Model calls and their estimated cost are recorded in the `llm_call` table.

## Checks

The tests need the database running. They use their own `autointel_test` database, which is recreated each time.

```sh
uv run ruff check .
uv run ruff format --check .
uv run mypy
uv run pytest
```
