"""Command-line entry point."""

import json
import time
from collections.abc import Callable
from datetime import datetime
from enum import StrEnum
from functools import partial
from pathlib import Path
from typing import Annotated

import httpx
import typer

from autointel.analytics.metrics import GroupBy, Measure, Query, Record, run
from autointel.analytics.report import write
from autointel.analytics.route import CannotCount, Form, Request, list_systems
from autointel.analytics.route import build_input as route_input
from autointel.analytics.route import check as check_form
from autointel.answering.baseline import Answer, AnswerError, answer
from autointel.answering.draft import Draft
from autointel.core.settings import (
    AnsweringConfig,
    RetrievalConfig,
    Settings,
    load_answering_config,
    load_document_config,
    load_evaluation_config,
    load_retrieval_config,
    load_scope,
)
from autointel.documents.fetch import fetch_documents
from autointel.documents.parse import parse_documents
from autointel.documents.revisions import update_superseded
from autointel.evaluation import answers as answer_checks
from autointel.evaluation.counts import CountQuestion
from autointel.evaluation.counts import compare as compare_count
from autointel.evaluation.search import CachedEmbedder, load_questions, rank_all, summarise
from autointel.ingestion import loader
from autointel.ingestion.normalise import load_component_systems, load_model_aliases
from autointel.ingestion.sources import SOURCES
from autointel.llm.calls import record
from autointel.llm.embeddings import Embedder, OpenAIEmbedder
from autointel.llm.structured import OpenAIModel
from autointel.retrieval import keywords
from autointel.retrieval.dense import Hit, embed_pending, find_pending
from autointel.retrieval.dense import search as dense_search
from autointel.retrieval.hybrid import HybridSearch
from autointel.retrieval.passages import update_passages
from autointel.retrieval.rerank import LocalReranker
from autointel.retrieval.vehicles import Vehicle, VehicleFinder, load_vehicle_words, load_vehicles
from autointel.storage.db import Connection, connect

app = typer.Typer(no_args_is_help=True)


class SourceName(StrEnum):
    all = "all"
    complaints = "complaints"
    recalls = "recalls"
    investigations = "investigations"
    communications = "communications"


@app.callback()
def main() -> None:
    """AutoIntel AI pipeline."""


@app.command()
def scope() -> None:
    """Show which vehicles the project covers."""
    current = load_scope(Settings().config_dir / "scope.yaml")
    years = current.model_years
    typer.echo(f"Makes: {', '.join(current.makes)}")
    typer.echo(f"Model years: {years.first}-{years.last}")


def latest_snapshot(raw_dir: Path) -> Path:
    snapshots = sorted(raw_dir.glob("[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]"))
    if not snapshots:
        raise typer.BadParameter(f"no dated folder in {raw_dir}")
    return snapshots[-1]


@app.command()
def ingest(
    source: Annotated[
        SourceName, typer.Argument(help="Which NHTSA source to load.")
    ] = SourceName.all,
    snapshot: Annotated[
        Path | None, typer.Option(help="Dated raw folder. Defaults to the newest.")
    ] = None,
) -> None:
    """Load NHTSA files into the database. Running it again changes nothing."""
    settings = Settings()
    folder = snapshot or latest_snapshot(settings.data_dir / "raw")
    rules = loader.Rules(
        scope=load_scope(settings.config_dir / "scope.yaml"),
        aliases=load_model_aliases(settings.config_dir / "model_aliases.yaml"),
        systems=load_component_systems(settings.config_dir / "component_systems.yaml"),
    )
    chosen = list(SOURCES.values()) if source is SourceName.all else [SOURCES[source.value]]
    with connect(settings) as conn:
        for item in chosen:
            try:
                stats = loader.ingest(conn, item, folder, rules)
            except loader.IngestionError as error:
                typer.echo(f"{item.name}: stopped, previous data kept: {error}", err=True)
                raise typer.Exit(1) from error
            details = ", ".join(f"{k.replace('_', ' ')} {v:,}" for k, v in stats.items())
            typer.echo(f"{item.name}: {details}")


@app.command()
def documents() -> None:
    """Download the configured set of PDFs and extract their text. Safe to run again."""
    settings = Settings()
    config = load_document_config(settings.config_dir / "documents.yaml")
    folder = settings.data_dir / "documents"
    with connect(settings) as conn, httpx.Client(timeout=60) as client:
        fetched = fetch_documents(conn, config, folder, client, typer.echo)
        typer.echo(f"fetched: {dict(fetched)}")
        typer.echo(f"parsed: {dict(parse_documents(conn, folder, config.max_pages))}")
    if fetched["failed"]:
        typer.echo("Some downloads failed. Run the command again to retry them.", err=True)
        raise typer.Exit(1)


def make_embedder(settings: Settings, model: str) -> OpenAIEmbedder | None:
    key = settings.openai_api_key.get_secret_value() if settings.openai_api_key else ""
    return OpenAIEmbedder(key, model) if key else None


@app.command()
def index() -> None:
    """Split all text into passages, then embed new or changed ones."""
    settings = Settings()
    config = load_retrieval_config(settings.config_dir / "retrieval.yaml")
    with connect(settings) as conn:
        typer.echo(f"superseded communications: {update_superseded(conn):,}")
        passages = update_passages(conn, config)
        conn.commit()
        typer.echo("passages: " + ", ".join(f"{k} {v:,}" for k, v in passages.items()))
        if passages["total"]:
            keywords.build(conn, config.strategy, settings.data_dir / "index")
            typer.echo("keyword index: built")

        pending = find_pending(conn, config.embedding_model, config.strategy)
        tokens = sum(item.tokens for item in pending)
        cost = tokens / 1e6 * config.embedding_price_per_million_tokens
        typer.echo(f"to embed: {len(pending):,} texts, {tokens:,} tokens, about ${cost:.2f}")
        embedder = make_embedder(settings, config.embedding_model)
        if embedder is None:
            typer.echo("No OPENAI_API_KEY in .env, so embedding was skipped.")
            return
        embed_pending(conn, embedder, pending, lambda n: typer.echo(f"embedded {n:,}"))


Baseline = Annotated[
    bool, typer.Option("--baseline", help="Use the simple search kept for comparison.")
]


def open_hybrid(
    settings: Settings,
    conn: Connection,
    embedder: Embedder,
    config: RetrievalConfig,
    rerank: bool,
) -> HybridSearch:
    words = load_vehicle_words(settings.config_dir / "vehicle_words.yaml")
    reranker = LocalReranker(config.rerank, settings.data_dir / "models") if rerank else None
    return HybridSearch(conn, embedder, config, words, settings.data_dir / "index", reranker)


def describe_vehicles(
    vehicles: list[Vehicle], everything: str = "all (no vehicle recognised in the question)"
) -> str:
    if not vehicles:
        return everything
    names = sorted({f"{v.make} {v.model}" for v in vehicles})
    years = sorted({v.model_year for v in vehicles})
    listed = ", ".join(names[:4]) + (f" and {len(names) - 4} more" if len(names) > 4 else "")
    return f"{listed}, {years[0]}" + (f"-{years[-1]}" if len(years) > 1 else "")


def find_hits(
    settings: Settings, conn: Connection, embedder: Embedder, question: str, limit: int,
    baseline: bool,
) -> list[Hit]:  # fmt: skip
    config = load_retrieval_config(settings.config_dir / "retrieval.yaml")
    if baseline:
        return dense_search(conn, embedder, question, config.strategy, limit)
    hybrid = open_hybrid(settings, conn, embedder, config, config.rerank.enabled)
    typer.echo(f"Vehicles searched: {describe_vehicles(hybrid.vehicles(question))}\n")
    return hybrid.search(question, limit)


@app.command()
def search(
    question: str,
    limit: Annotated[int, typer.Option(min=1, max=50)] = 5,
    baseline: Baseline = False,
) -> None:
    """Show the passages that best match a question."""
    settings = Settings()
    config = load_retrieval_config(settings.config_dir / "retrieval.yaml")
    embedder = make_embedder(settings, config.embedding_model)
    if embedder is None:
        raise typer.BadParameter("OPENAI_API_KEY is missing from .env")
    with connect(settings) as conn:
        for hit in find_hits(settings, conn, embedder, question, limit, baseline):
            page = f" page {hit.page_number}" if hit.page_number else ""
            typer.echo(f"{hit.similarity:.3f} {hit.source_type} {hit.source_key}{page}")
            typer.echo(f"  {' '.join(hit.text.split())[:300]}\n")


@app.command()
def evaluate_search(
    split: Annotated[str, typer.Option(help="dev for tuning, test for a final score.")] = "dev",
) -> None:
    """Compare the search methods on questions with known answers."""
    settings = Settings()
    config = load_retrieval_config(settings.config_dir / "retrieval.yaml")
    questions = [
        q for q in load_questions(settings.evaluation_dir / "search.yaml") if q.split == split
    ]
    if not questions:
        raise typer.BadParameter("use dev or test", param_hint="--split")
    embedder = make_embedder(settings, config.embedding_model)
    if embedder is None:
        raise typer.BadParameter("OPENAI_API_KEY is missing from .env")
    cached = CachedEmbedder(embedder, [q.question for q in questions])
    with connect(settings) as conn:
        methods: dict[str, Callable[[str], list[Hit]]] = {
            "baseline": lambda q: dense_search(conn, cached, q, config.strategy, 10),
            "hybrid": partial(open_hybrid(settings, conn, cached, config, False).search, limit=10),
            "reranked": partial(open_hybrid(settings, conn, cached, config, True).search, limit=10),
        }
        ranks = {}
        for name, method in methods.items():
            started = time.monotonic()
            ranks[name] = rank_all(conn, questions, method)
            seconds = (time.monotonic() - started) / len(questions)
            typer.echo(f"{name}: {seconds:.2f} s per question")
    for name, found in ranks.items():
        groups = [("all", found)]
        for kind in sorted({q.kind for q in questions}):
            chosen = [r for r, q in zip(found, questions, strict=True) if q.kind == kind]
            groups.append((kind, chosen))
        for label, values in groups:
            score = summarise(values)
            typer.echo(
                f"{name:9} {label:14} {score.questions:3} questions,"
                f" top 5 {score.found_in_5:4.0%}, top 10 {score.found_in_10:4.0%},"
                f" mean reciprocal rank {score.reciprocal_rank:.2f}"
            )
    typer.echo(
        f"\nPosition of the first correct source: {', '.join(ranks)} (- is not in the top 10)"
    )
    for question, *positions in zip(questions, *ranks.values(), strict=True):
        typer.echo("".join(f"{p or '-':>4}" for p in positions) + f"  {question.question}")


def show(result: Answer) -> None:
    if result.claims:
        for claim in result.claims:
            marks = "".join(f"[{n}]" for n in dict.fromkeys(q.passage for q in claim.quotes))
            cited = {result.passages[q.passage - 1][0].source_type for q in claim.quotes}
            note = " (owner reports only, not verified)" if cited == {"complaint"} else ""
            typer.echo(f"- {claim.text} {marks}{note}")
        if result.missing:
            typer.echo(f"\nNot covered: {result.missing}")
        typer.echo("\nSources")
    else:
        typer.echo("The evidence found does not answer this question.")
        if result.missing:
            typer.echo(f"Missing: {result.missing}")
        typer.echo("\nPassages searched")
    quotes: dict[int, dict[str, None]] = {}
    for claim in result.claims:
        for quote in claim.quotes:
            quotes.setdefault(quote.passage, {})[quote.text] = None
    for number, (hit, source) in enumerate(result.passages, start=1):
        if result.claims and number not in quotes:
            continue
        page = f", page {hit.page_number}" if hit.page_number else ""
        typer.echo(f"[{number}] {source.title}, {source.date or 'no date'}{page}")
        typer.echo(f"    {source.vehicles}")
        if source.replaced_by:
            typer.echo(f"    Older version, replaced by {source.replaced_by}")
        for text in quotes.get(number, {}):
            typer.echo(f'    "{text}"')
        if source.url:
            typer.echo(f"    {source.url}")
    if result.rejected_quotes:
        typer.echo(
            f"\nRemoved {result.rejected_quotes} quotes that were not in their source,"
            f" and {result.rejected_claims} claims left without support."
        )
    typer.echo(f"\n{result.model}, about ${result.cost_usd:.5f}")


def open_finder(settings: Settings, conn: Connection) -> VehicleFinder:
    words = load_vehicle_words(settings.config_dir / "vehicle_words.yaml")
    return VehicleFinder(load_vehicles(conn), words)


def route(
    settings: Settings, conn: Connection, config: AnsweringConfig, question: str
) -> Request | None:
    """Return the count the question asks for, or None when it needs documents."""
    assert settings.openai_api_key is not None
    model = OpenAIModel(
        settings.openai_api_key.get_secret_value(),
        config.model,
        Form,
        config.reasoning_effort,
        config.max_output_tokens,
    )
    systems = list_systems(conn)
    last_day = run(conn, Query()).last_day
    instructions = (settings.prompt_dir / f"{config.route_prompt}.md").read_text(encoding="utf-8")
    reply = model.ask(instructions, route_input(question, systems, last_day))
    record(
        conn, "route", config.model, config.route_prompt, reply, config.input_price,
        config.output_price,
    )  # fmt: skip
    if reply.content is None:
        raise AnswerError(f"the model's reply was {reply.outcome}")
    if reply.content.kind == "text":
        return None
    return check_form(reply.content, question, open_finder(settings, conn), systems)


@app.command()
def stats(
    vehicle: Annotated[
        str, typer.Argument(help='Such as "2021 Ford Explorer". Empty for all.')
    ] = "",
    count: Annotated[Record, typer.Option(help="What to count.")] = "complaints",
    measure: Annotated[Measure, typer.Option(help="Complaints only.")] = "records",
    system: Annotated[str | None, typer.Option(help="Component group, such as ENGINE.")] = None,
    word: Annotated[str | None, typer.Option(help="Word in the complaint text.")] = None,
    by: Annotated[GroupBy, typer.Option(help="Break the number down.")] = "none",
    trend: Annotated[bool, typer.Option("--trend", help="Did the monthly number change?")] = False,
    since: Annotated[datetime | None, typer.Option(formats=["%Y-%m-%d"])] = None,
    until: Annotated[datetime | None, typer.Option(formats=["%Y-%m-%d"])] = None,
) -> None:
    """Count records directly. Free, and needs no API key."""
    settings = Settings()
    with connect(settings) as conn:
        form = Form(
            kind="count", record=count, measure=measure, system=system.upper() if system else None,
            word=word, date_from=since.date() if since else None,
            date_to=until.date() if until else None, group_by=by, trend=trend,
            vehicles=[vehicle] if vehicle.strip() else [], unsupported="",
        )  # fmt: skip
        try:
            request = check_form(form, vehicle, open_finder(settings, conn), list_systems(conn))
        except CannotCount as error:
            raise typer.BadParameter(str(error)) from error
        for line in write(conn, request, describe_vehicles(request.vehicles, "all in the data")):
            typer.echo(line)


@app.command()
def evaluate_counts(
    split: Annotated[str, typer.Option(help="dev for tuning, test for a final score.")] = "dev",
) -> None:
    """Compare counting questions with separately written SQL."""
    settings = Settings()
    config = load_answering_config(settings.config_dir / "answering.yaml")
    if settings.openai_api_key is None:
        raise typer.BadParameter("OPENAI_API_KEY is missing from .env")
    questions = [
        q
        for q in answer_checks.load(settings.evaluation_dir / "counts.yaml", CountQuestion)
        if q.split == split
    ]
    right = 0
    with connect(settings) as conn:
        for item in questions:
            try:
                request = route(settings, conn, config, item.question)
            except CannotCount as error:
                problem = "" if item.expect == "refuse" else f"refused: {error}"
            except AnswerError as error:
                problem = str(error)
            else:
                problem = compare_count(conn, item, request)
            right += not problem
            typer.echo(f"{'ok   ' if not problem else 'WRONG'} {item.expect:6} {item.question}")
            if problem:
                typer.echo(f"      {problem}")
    typer.echo(f"{right} of {len(questions)} right")


@app.command()
def ask(question: str, baseline: Baseline = False) -> None:
    """Answer a question with checked quotes, or say that the evidence is missing."""
    settings = Settings()
    retrieval = load_retrieval_config(settings.config_dir / "retrieval.yaml")
    config = load_answering_config(settings.config_dir / "answering.yaml")
    instructions = (settings.prompt_dir / f"{config.prompt}.md").read_text(encoding="utf-8")
    embedder = make_embedder(settings, retrieval.embedding_model)
    if embedder is None or settings.openai_api_key is None:
        raise typer.BadParameter("OPENAI_API_KEY is missing from .env")
    if not question.strip():
        raise typer.BadParameter("the question is empty")
    writer = OpenAIModel(
        settings.openai_api_key.get_secret_value(),
        config.model,
        Draft,
        config.reasoning_effort,
        config.max_output_tokens,
    )
    with connect(settings) as conn:
        if not baseline:
            try:
                request = route(settings, conn, config, question)
            except CannotCount as error:
                typer.echo(f"This can't be counted from the data. {error}")
                return
            except AnswerError as error:
                typer.echo(f"No answer: {error}", err=True)
                raise typer.Exit(1) from error
            if request:
                named = describe_vehicles(request.vehicles, "all in the data")
                for line in write(conn, request, named):
                    typer.echo(line)
                return
        limit = config.baseline_passages if baseline else config.passages
        hits = find_hits(settings, conn, embedder, question, limit, baseline)
        try:
            show(answer(conn, writer, question, hits, config, instructions))
        except AnswerError as error:
            typer.echo(f"No answer: {error}", err=True)
            raise typer.Exit(1) from error


@app.command()
def evaluate_answers() -> None:
    """Write answers to the test questions and have a stronger model check every claim."""
    settings = Settings()
    retrieval = load_retrieval_config(settings.config_dir / "retrieval.yaml")
    config = load_answering_config(settings.config_dir / "answering.yaml")
    judging = load_evaluation_config(settings.config_dir / "evaluation.yaml")
    embedder = make_embedder(settings, retrieval.embedding_model)
    if embedder is None or settings.openai_api_key is None:
        raise typer.BadParameter("OPENAI_API_KEY is missing from .env")
    key = settings.openai_api_key.get_secret_value()
    questions = answer_checks.load(
        settings.evaluation_dir / "answers.yaml", answer_checks.AnswerQuestion
    )
    checks = answer_checks.load(
        settings.evaluation_dir / "judge_checks.yaml", answer_checks.JudgeCheck
    )

    def prompt(name: str) -> str:
        return (settings.prompt_dir / f"{name}.md").read_text(encoding="utf-8")

    with connect(settings) as conn:
        model = OpenAIModel(
            key, judging.judge_model, answer_checks.Judgement, judging.reasoning_effort,
            judging.max_output_tokens,
        )  # fmt: skip
        judge = answer_checks.Judge(conn, model, judging, prompt(judging.judge_prompt))
        checked = answer_checks.check_judge(judge, checks)
        right = sum((v.verdict == "supported") == c.supported for c, v in checked)
        typer.echo(f"judge agrees with {right} of {len(checked)} known verdicts")
        for check, verdict in checked:
            if (verdict.verdict == "supported") != check.supported:
                typer.echo(f"  wrong: {verdict.verdict}: {check.claim} ({verdict.reason})")

        cached = CachedEmbedder(embedder, [q.question for q in questions])
        hybrid = open_hybrid(settings, conn, cached, retrieval, retrieval.rerank.enabled)
        writer = OpenAIModel(
            key, config.model, Draft, config.reasoning_effort, config.max_output_tokens
        )
        found = [(q.question, hybrid.search(q.question, config.passages)) for q in questions]
        written = list(
            answer_checks.write_answers(
                conn, writer, config, prompt(config.prompt), found, judging.workers
            )
        )
        results = answer_checks.assess(questions, written, judge)

    folder = settings.data_dir / "evaluation"
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"answers-{datetime.now():%Y%m%d-%H%M%S}.json"
    content = {
        "writer": config.model, "prompt": config.prompt, "judge": judging.judge_model,
        "judge_prompt": judging.judge_prompt, "results": [r.model_dump() for r in results],
    }  # fmt: skip
    path.write_text(json.dumps(content, indent=1, ensure_ascii=False), encoding="utf-8")
    for name, (count, total) in answer_checks.summarise(results)._asdict().items():
        typer.echo(f"{name:12} {count:3} of {total:3} ({count / max(total, 1):.0%})")
    cost = judge.cost + sum(a.cost_usd for a in written if isinstance(a, Answer))
    typer.echo(f"about ${cost:.3f}, details in {path}")
