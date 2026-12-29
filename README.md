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

`search` and `ask` recognise makes, models and model years in the question, combine meaning with keywords, search official sources separately from complaints, and leave out bulletins that have a findable replacement. A small local model then reranks the best 30 results. It is downloaded once (284 MB) into `data/models`. Add `--baseline` for the simple search kept for comparison.

`uv run autointel evaluate-search --split test` compares the methods on questions with known answers. On 55 questions written before the reranker was built:

| Search | Correct source in top 5 | Top 10 | Mean reciprocal rank |
|---|---|---|---|
| Baseline (embeddings only) | 73% | 84% | 0.62 |
| Hybrid (filters, BM25, source preferences) | 89% | 93% | 0.83 |
| Hybrid + reranker | 98% | 98% | 0.86 |

The questions were written from sampled records, so real questions may be harder. This measures finding the source, not the quality of the answer.

`ask` answers only from the passages it finds. Each claim carries quotes, and code checks that every quote appears in its source. Claims without a valid quote are removed, and if none are left it says the evidence is missing. The check shows that a quote is real, not that it proves the claim.

Embedding, search and `ask` need `OPENAI_API_KEY` in `.env`. Embedding sends NHTSA's public text, with phone numbers, emails and full VINs masked in complaints, to OpenAI. `search` and `ask` also send your question. Model calls and their estimated cost are recorded in the `llm_call` table.

## Counts and trends

```sh
uv run autointel ask "How many 2021 Explorer complaints mention the transmission?"
uv run autointel stats "2021 Ford Explorer" --by system
uv run autointel stats "Ford Bronco Sport" --trend
```

In `ask`, a model only turns the question into a fixed form. Tested SQL does the counting, on distinct records, and a question with a condition the form cannot express is refused rather than counted without it. `stats` uses the same queries with no model or API key. Trends compare the last six complete months with the six before, allowing for normal variation. Counts are not failure rates: they also depend on sales, age and publicity.

`uv run autointel evaluate-counts --split test` checks counting questions against separately written SQL. The first held-back run got 20 of 20 right.

## Answer quality

`uv run autointel evaluate-answers` answers 40 questions with known facts, 14 of them unanswerable, and has a stronger model check every claim against its source. It costs about $0.15. The judge is first tested on 16 claims with known verdicts. First run, 2026-12-28:

| Measure | Result |
|---|---|
| Judge agrees with known verdicts | 16 of 16 |
| Answered when it should | 26 of 26 |
| Declined when it should | 13 of 14 |
| Claims supported / partly / unsupported | 58 / 7 / 0 of 65 |
| Expected facts stated | 38 of 49 |

These are automatic verdicts on a small set and have not yet been compared with a human reviewer.

The answer test and the `--split test` runs of the other two save their results in `evaluation/results`, replacing the last run. The app's **Test results** page reads these files.

## Web app

```sh
uv run autointel app
```

Then open <http://localhost:8501>. **Ask** answers a question and shows the exact quotes and sources, or how a number was counted. **Overview** shows complaints over time and by component, filtered by make, model, model year and component. **Test results** shows the saved test runs with 95% intervals, speed, cost and every failure. The API runs on port 8000, with its description at `/docs`.

The vehicle photos come from Wikimedia Commons and keep their own licences, listed with their authors in [photos.yaml](src/autointel/ui/static/photos.yaml).

Both parts accept connections from this computer only, because there is no login. `config/app.yaml` limits the question length, the questions per minute and the OpenAI cost per day. The charts need no OpenAI key. Restart the app after `ingest` or `index`.

## Checks

The tests need the database running. They use their own `autointel_test` database, which is recreated each time.

```sh
uv run ruff check .
uv run ruff format --check .
uv run mypy
uv run pytest
```
