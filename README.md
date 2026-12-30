# AutoIntel-AI

**[Try it live](https://autointel-ai.fly.dev)** · `RAG` `hybrid search` `reranking` `pgvector` `LLM evaluation`

Ask questions about vehicle problems and get answers with the exact quotes behind them, from public NHTSA data on Ford, Toyota and Chevrolet vehicles (model years 2021-2025).

It uses **retrieval-augmented generation (RAG)**: the app first finds the most relevant passages with hybrid search (keywords and embeddings) and a reranker, then a language model writes an answer from those passages only.

![First page of the app, with a question box, example questions and vehicle photos](docs/images/home.jpg)

Owners' complaints, recalls, investigations and repair bulletins are public but hard to use: there are tens of thousands of records, and many bulletins are PDFs. This project makes them searchable and is built around three rules:

- **Show the evidence.** Code checks that every quote in an answer really appears in its source.
- **Never let the model invent a number.** The model only decides what to count. Tested SQL does the counting.
- **Say when the answer isn't there.** If the evidence is missing, the app says so.

## What it looks like

**An answer with its source.** Each statement comes with the exact quote, the document and the page.

![An answer about a flickering screen, with the quoted repair bulletin](docs/images/answer.jpg)

**A vehicle at a glance.** Complaints over time and by part, with unusual months pointed out.

![Complaints about the Ford Bronco Sport, with a chart and an unusual month marked](docs/images/vehicle.jpg)

**Its own test results.** Scores with their uncertainty, and every mistake listed.

![Test results page with scores and 95% intervals](docs/images/tests.jpg)

## How it works

```mermaid
flowchart TD
    data["NHTSA data<br/>complaints, recalls, investigations, bulletins"] --> db[("PostgreSQL + pgvector")]
    q(["Your question"]) --> route{"Does it ask<br/>for a number?"}
    route -- "Yes" --> form["Model fills in a form,<br/>code checks it"]
    form --> sql["Fixed SQL counts"]
    route -- "No" --> search["Search by meaning and keywords,<br/>filtered by vehicle"]
    search --> rerank["Local model reranks<br/>the best results"]
    rerank --> write["Model writes an answer<br/>with quotes"]
    write --> check["Code checks<br/>every quote"]
    db -.-> sql
    db -.-> search
    sql --> a(["Answer with evidence,<br/>or a clear no"])
    check --> a
```

**Built with** Python, PostgreSQL with pgvector, OpenAI models, BM25, a local ONNX reranker, FastAPI, Streamlit and Plotly.

## Results

Measured on questions with known answers:

| Test | Result | 95% interval |
|---|---|---|
| Right source in the first five results | 54 of 55 (simple search: 40 of 55) | 90% to 100% |
| Statements fully supported by their source | 58 of 65 | 82% to 96% |
| Declined when the data has no answer | 13 of 14 | 69% to 99% |
| Counting questions right | 20 of 20 | 84% to 100% |

The tests are small, and a stronger model judged the written answers, not a person. [Search](#load-data), [counting](#counts-and-trends) and [answer quality](#answer-quality) are explained below.

Complaints are unverified owner reports, and their number depends on sales, age and publicity, so they are not failure rates. This project is not connected to NHTSA or the manufacturers. More about the data is in the [data check](docs/data-check.md).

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

The vehicle photos come from Wikimedia Commons and keep their own licences, listed with their authors in [photos.yaml](src/autointel/ui/static/photos.yaml). This includes the photos visible in the screenshots above.

Run this way, both parts accept connections from this computer only, because there is no login. `config/app.yaml` limits the question length, the questions per minute and per visitor, and the OpenAI cost per day and month. The charts need no OpenAI key. Restart the app after `ingest` or `index`.

## Public site

[autointel-ai.fly.dev](https://autointel-ai.fly.dev) runs on one small Fly.io machine that sleeps when nobody is visiting. Only the pages are public. The API and the database accept connections from inside the machine only, and the app's database account can't change the data.

`config/app.public.yaml` sets stricter limits: $0.20 a day and $3 a month for OpenAI, 15 questions a day per visitor and 6 a minute in total. A question only starts if its highest possible cost still fits, and a lost connection counts as that highest cost. When a limit is reached, questions stop and the charts keep working. Visitors' addresses are kept in memory only, to count questions.

To publish new code or data:

```sh
mkdir -p data/deploy
docker compose exec -T db pg_dump -U autointel -d autointel -Fc -Z zstd:9 --no-owner \
  --exclude-table-data=llm_call --exclude-table-data=rejected_record > data/deploy/autointel.dump
fly deploy --ha=false
```

The machine loads the data again only when the file has changed, and keeps its spending record.

## Checks

The tests need the database running. They use their own `autointel_test` database, which is recreated each time.

```sh
uv run ruff check .
uv run ruff format --check .
uv run mypy
uv run pytest
```
