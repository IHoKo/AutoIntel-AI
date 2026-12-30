"""HTTP API for the web app. It has no login, so it must only listen on its own computer."""

import logging
import uuid
from collections.abc import AsyncIterator, Awaitable, Callable, Iterator
from contextlib import asynccontextmanager
from threading import Lock
from typing import Annotated, NamedTuple

import openai
import psycopg
from fastapi import Depends, FastAPI, Header, HTTPException, Query, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.middleware.trustedhost import TrustedHostMiddleware

from autointel.analytics import metrics, route
from autointel.analytics.report import Report, build
from autointel.answering.baseline import AnswerError
from autointel.api import schemas
from autointel.api.limits import RateLimit, VisitorLimit
from autointel.api.present import counted, written
from autointel.api.quality import load_quality
from autointel.assistant import Assistant, MissingKey
from autointel.core.settings import AppConfig, Settings, load_app_config
from autointel.llm.calls import record_lost, spent
from autointel.retrieval.vehicles import load_vehicles
from autointel.storage.db import Connection, connect

logger = logging.getLogger("autointel.api")

_CODES = {
    404: "not_found",
    405: "method_not_allowed",
    422: "invalid_request",
    429: "too_many_requests",
    502: "model_failed",
    503: "unavailable",
}


class Filters(NamedTuple):
    # None means every vehicle.
    vehicle_ids: list[int] | None
    system: str | None


def open_assistant(settings: Settings) -> Assistant | None:
    """Load everything before the first question. Charts still work without an OpenAI key."""
    try:
        assistant = Assistant.open(settings)
    except MissingKey:
        logger.warning("No OPENAI_API_KEY in .env: charts work, questions do not.")
        return None
    with connect(settings) as conn:
        assistant.prepare(conn)
    return assistant


def failure(request: Request, status: int, message: str) -> JSONResponse:
    request_id = getattr(request.state, "request_id", "")
    body = schemas.ErrorBody(
        code=_CODES.get(status, "error"), message=message, request_id=request_id
    )
    return JSONResponse(
        {"error": body.model_dump()}, status_code=status, headers={"X-Request-ID": request_id}
    )


def get_conn(request: Request) -> Iterator[Connection]:
    with connect(request.app.state.settings) as conn:
        yield conn


Conn = Annotated[Connection, Depends(get_conn)]


def get_filters(
    conn: Conn,
    make: str | None = None,
    model: str | None = None,
    year_from: Annotated[int | None, Query(ge=1900, le=2100)] = None,
    year_to: Annotated[int | None, Query(ge=1900, le=2100)] = None,
    system: str | None = None,
) -> Filters:
    if system is not None and system not in route.list_systems(conn):
        raise HTTPException(422, "This component group is not in the data.")
    if make is None and model is None and year_from is None and year_to is None:
        return Filters(None, system)
    chosen = [
        v.vehicle_id
        for v in load_vehicles(conn)
        if (make is None or v.make == make)
        and (model is None or v.model == model)
        and (year_from is None or v.model_year >= year_from)
        and (year_to is None or v.model_year <= year_to)
    ]
    if not chosen:
        raise HTTPException(422, "No vehicle in the data matches these filters.")
    return Filters(chosen, system)


Chosen = Annotated[Filters, Depends(get_filters)]


def create_app(
    settings: Settings | None = None,
    limits: AppConfig | None = None,
    opener: Callable[[Settings], Assistant | None] = open_assistant,
) -> FastAPI:
    settings = settings or Settings()
    limits = limits or load_app_config(settings.config_dir / settings.app_limits_file)
    rate = RateLimit(limits.questions_per_minute)
    visitors = VisitorLimit(limits.questions_per_visitor_per_day)
    # One question at a time: the spending check stays exact and the reranker uses many cores.
    busy = Lock()

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        app.state.assistant = opener(settings)
        yield

    app = FastAPI(title="AutoIntel AI", version="0.1.0", lifespan=lifespan)
    app.state.settings = settings
    # Refuses other host names, so a website can't reach this API through a visitor's browser.
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=["127.0.0.1", "localhost"])

    @app.middleware("http")
    async def add_request_id(
        request: Request, call_next: Callable[[Request], Awaitable[Response]]
    ) -> Response:
        request.state.request_id = uuid.uuid4().hex
        response = await call_next(request)
        response.headers["X-Request-ID"] = request.state.request_id
        return response

    @app.exception_handler(StarletteHTTPException)
    async def http_error(request: Request, error: StarletteHTTPException) -> JSONResponse:
        return failure(request, error.status_code, str(error.detail))

    @app.exception_handler(RequestValidationError)
    async def invalid(request: Request, error: RequestValidationError) -> JSONResponse:
        problems = [f"{'.'.join(map(str, e['loc'][1:]))}: {e['msg']}" for e in error.errors()]
        return failure(request, 422, "; ".join(problems))

    @app.exception_handler(psycopg.OperationalError)
    async def no_database(request: Request, error: psycopg.OperationalError) -> JSONResponse:
        logger.error("database error: %s", error)
        return failure(request, 503, "The database can't be reached. Is Docker running?")

    @app.exception_handler(openai.OpenAIError)
    async def no_model(request: Request, error: openai.OpenAIError) -> JSONResponse:
        logger.error("OpenAI error: %s", type(error).__name__)
        return failure(request, 502, "OpenAI did not answer. Please try again in a moment.")

    @app.exception_handler(AnswerError)
    async def no_answer(request: Request, error: AnswerError) -> JSONResponse:
        return failure(request, 502, f"No usable answer: {error}.")

    @app.exception_handler(LookupError)
    async def no_data(request: Request, error: LookupError) -> JSONResponse:
        logger.error("missing data: %s", error)
        return failure(request, 503, "The data is not loaded yet, or not indexed.")

    @app.exception_handler(Exception)
    async def unexpected(request: Request, error: Exception) -> JSONResponse:
        return failure(request, 500, "Something went wrong. The details are in the server log.")

    @app.get("/health")
    def health() -> dict[str, str]:
        return {"status": "ok"}

    @app.get("/ready")
    def ready(conn: Conn) -> dict[str, bool]:
        metrics.run(conn, metrics.Query())
        return {"database": True, "questions": app.state.assistant is not None}

    @app.get("/v1/metadata/scope")
    def scope(conn: Conn) -> schemas.Scope:
        years: dict[tuple[str, str], list[int]] = {}
        for vehicle in sorted(load_vehicles(conn), key=lambda v: v[1:]):
            years.setdefault((vehicle.make, vehicle.model), []).append(vehicle.model_year)
        return schemas.Scope(
            data_through=metrics.run(conn, metrics.Query()).last_day,
            vehicles=[schemas.Model(make=m, model=n, years=y) for (m, n), y in years.items()],
            systems=route.list_systems(conn),
            max_question_chars=limits.max_question_chars,
        )

    @app.get("/v1/metadata/freshness")
    def freshness(conn: Conn) -> schemas.Freshness:
        rows = conn.execute(
            "SELECT DISTINCT ON (source) source, snapshot, finished_at FROM ingestion_run"
            " WHERE status = 'succeeded' ORDER BY source, run_id DESC"
        ).fetchall()
        records: tuple[metrics.Record, ...] = (
            "complaints", "recalls", "investigations", "communications",
        )  # fmt: skip
        loaded = {source: (snapshot, finished) for source, snapshot, finished in rows}
        return schemas.Freshness(
            data_through=metrics.run(conn, metrics.Query()).last_day,
            sources=[
                schemas.SourceFreshness(
                    source=name,
                    snapshot=loaded[name][0],
                    loaded_at=loaded[name][1],
                    records=metrics.run(conn, metrics.Query(record=name)).total,
                )
                for name in records
                if name in loaded
            ],
        )

    @app.get("/v1/analytics/totals")
    def totals(conn: Conn, chosen: Chosen) -> schemas.Totals:
        query = metrics.Query(vehicle_ids=chosen.vehicle_ids, system=chosen.system)
        complaints = metrics.run(conn, query)

        def count(record: metrics.Record, measure: metrics.Measure = "records") -> int:
            return metrics.run(conn, query._replace(record=record, measure=measure)).total

        def count_loaded(record: metrics.Record) -> int | None:
            try:
                return count(record)
            except LookupError:
                return None

        return schemas.Totals(
            data_through=complaints.last_day,
            complaints=complaints.total,
            crashes=count("complaints", "crashes"),
            fires=count("complaints", "fires"),
            recalls=count_loaded("recalls"),
            investigations=count_loaded("investigations"),
        )

    @app.get("/v1/analytics/trends")
    def trends(conn: Conn, chosen: Chosen) -> schemas.Trend:
        query = metrics.Query(
            vehicle_ids=chosen.vehicle_ids, system=chosen.system, group_by="month"
        )
        report = build(conn, route.Request(query, True, []), "")
        return schemas.Trend(
            data_through=metrics.run(conn, metrics.Query()).last_day,
            months=[schemas.Count(label=row.label, value=row.value) for row in report.rows],
            unfinished=report.unfinished,
            summary=report.trend,
        )

    @app.get("/v1/analytics/components")
    def components(conn: Conn, chosen: Chosen) -> schemas.Components:
        """Every component group for the vehicles, also when one is chosen, to compare it."""
        result = metrics.run(conn, metrics.Query(vehicle_ids=chosen.vehicle_ids, group_by="system"))
        return schemas.Components(
            data_through=result.last_day,
            total=result.total,
            components=[
                schemas.Count(label=row.label, value=row.value, share=row.value / result.total)
                for row in result.rows
            ],
        )

    @app.get("/v1/evaluations")
    def evaluations() -> schemas.Evaluations:
        return load_quality(settings.results_dir)

    @app.post("/v1/ask")
    def ask(
        conn: Conn, body: schemas.Question, x_visitor: Annotated[str, Header()] = ""
    ) -> schemas.Answer:
        question = body.question.strip()
        if not question:
            raise HTTPException(422, "Please type a question.")
        if len(question) > limits.max_question_chars:
            raise HTTPException(
                422, f"Please keep the question under {limits.max_question_chars} characters."
            )
        assistant: Assistant | None = app.state.assistant
        if assistant is None:
            raise HTTPException(503, "Questions need OPENAI_API_KEY in the .env file.")
        if not rate.allow():
            raise HTTPException(429, "Too many questions in a minute. Please wait a little.")
        if not visitors.allow(x_visitor):
            raise HTTPException(
                429,
                f"You have asked {limits.questions_per_visitor_per_day} questions today, which is"
                " the limit. The Overview page still works.",
            )
        with busy:
            reserve = limits.question_reserve_usd
            if spent(conn, "day") + reserve > limits.daily_budget_usd:
                raise HTTPException(
                    429,
                    "Today's spending limit for questions is reached. Please come back tomorrow."
                    " The Overview page still works.",
                )
            if spent(conn, "month") + reserve > limits.monthly_budget_usd:
                raise HTTPException(
                    429,
                    "This month's spending limit for questions is reached. The Overview page still"
                    " works.",
                )
            data_through = metrics.run(conn, metrics.Query()).last_day
            try:
                result = assistant.ask(conn, question)
            except route.CannotCount as error:
                return schemas.CannotCountAnswer(data_through=data_through, reason=str(error))
            except openai.APIConnectionError:
                record_lost(conn, reserve)
                raise
        if isinstance(result, Report):
            return counted(result, data_through)
        return written(result, data_through)

    return app
