"""Answer a question: count when it asks for a number, otherwise search and quote."""

from pathlib import Path
from typing import NamedTuple

from autointel.analytics.metrics import Query, run
from autointel.analytics.report import Report, build
from autointel.analytics.route import Form, Request, check, list_systems
from autointel.analytics.route import build_input as route_input
from autointel.answering.baseline import Answer, AnswerError, answer
from autointel.answering.draft import Draft
from autointel.core.settings import (
    AnsweringConfig,
    RetrievalConfig,
    Settings,
    load_answering_config,
    load_retrieval_config,
)
from autointel.llm.calls import record
from autointel.llm.embeddings import Embedder, OpenAIEmbedder
from autointel.llm.structured import Model, OpenAIModel
from autointel.retrieval.dense import Hit
from autointel.retrieval.dense import search as dense_search
from autointel.retrieval.hybrid import HybridSearch
from autointel.retrieval.rerank import LocalReranker
from autointel.retrieval.vehicles import Vehicle, VehicleFinder, load_vehicle_words, load_vehicles
from autointel.storage.db import Connection


class MissingKey(Exception):
    """There is no OpenAI key, so questions in words cannot be answered."""


class Found(NamedTuple):
    vehicles: str
    answer: Answer


def make_embedder(settings: Settings, model: str) -> OpenAIEmbedder | None:
    key = settings.openai_api_key.get_secret_value() if settings.openai_api_key else ""
    return OpenAIEmbedder(key, model) if key else None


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


def open_finder(settings: Settings, conn: Connection) -> VehicleFinder:
    words = load_vehicle_words(settings.config_dir / "vehicle_words.yaml")
    return VehicleFinder(load_vehicles(conn), words)


def describe_vehicles(
    vehicles: list[Vehicle], everything: str = "all (no vehicle recognised in the question)"
) -> str:
    if not vehicles:
        return everything
    names = sorted({f"{v.make} {v.model}" for v in vehicles})
    years = sorted({v.model_year for v in vehicles})
    listed = ", ".join(names[:4]) + (f" and {len(names) - 4} more" if len(names) > 4 else "")
    return f"{listed}, {years[0]}" + (f"-{years[-1]}" if len(years) > 1 else "")


def read_prompt(folder: Path, name: str) -> str:
    return (folder / f"{name}.md").read_text(encoding="utf-8")


class Assistant:
    """The models and settings needed for questions, opened once and used for many."""

    def __init__(
        self,
        settings: Settings,
        config: AnsweringConfig,
        embedder: Embedder,
        router: Model[Form],
        writer: Model[Draft],
    ) -> None:
        self._settings = settings
        self._config = config
        self._retrieval = load_retrieval_config(settings.config_dir / "retrieval.yaml")
        self._embedder = embedder
        self._router = router
        self._writer = writer
        self._search: HybridSearch | None = None

    @classmethod
    def open(cls, settings: Settings) -> "Assistant":
        config = load_answering_config(settings.config_dir / "answering.yaml")
        retrieval = load_retrieval_config(settings.config_dir / "retrieval.yaml")
        embedder = make_embedder(settings, retrieval.embedding_model)
        if embedder is None or settings.openai_api_key is None:
            raise MissingKey("OPENAI_API_KEY is missing from .env")
        key = settings.openai_api_key.get_secret_value()
        limits = (config.reasoning_effort, config.max_output_tokens)
        return cls(
            settings,
            config,
            embedder,
            OpenAIModel(key, config.model, Form, *limits),
            OpenAIModel(key, config.model, Draft, *limits),
        )

    def prepare(self, conn: Connection) -> HybridSearch:
        """Load the search indexes and the reranker, unless they are already loaded."""
        if self._search is None:
            rerank = self._retrieval.rerank.enabled
            self._search = open_hybrid(
                self._settings, conn, self._embedder, self._retrieval, rerank
            )
        return self._search

    def route(self, conn: Connection, question: str) -> Request | None:
        """Return the count the question asks for, or None when it needs documents."""
        config = self._config
        systems = list_systems(conn)
        content = route_input(question, systems, run(conn, Query()).last_day)
        instructions = read_prompt(self._settings.prompt_dir, config.route_prompt)
        reply = self._router.ask(instructions, content)
        record(
            conn, "route", config.model, config.route_prompt, reply, config.input_price,
            config.output_price,
        )  # fmt: skip
        if reply.content is None:
            raise AnswerError(f"the model's reply was {reply.outcome}")
        if reply.content.kind == "text":
            return None
        return check(reply.content, question, open_finder(self._settings, conn), systems)

    def ask(self, conn: Connection, question: str) -> Report | Found:
        """Raises CannotCount for a count that can't be done, AnswerError for an unusable reply."""
        request = self.route(conn, question)
        if request:
            return build(conn, request, describe_vehicles(request.vehicles, "all in the data"))
        search = self.prepare(conn).using(conn)
        hits = search.search(question, self._config.passages)
        vehicles = describe_vehicles(search.vehicles(question))
        return Found(vehicles, self._write(conn, question, hits))

    def ask_baseline(self, conn: Connection, question: str) -> Found:
        """Use the first, simple search, kept for comparison. It never counts."""
        strategy, limit = self._retrieval.strategy, self._config.baseline_passages
        hits = dense_search(conn, self._embedder, question, strategy, limit)
        return Found("all", self._write(conn, question, hits))

    def _write(self, conn: Connection, question: str, hits: list[Hit]) -> Answer:
        instructions = read_prompt(self._settings.prompt_dir, self._config.prompt)
        return answer(conn, self._writer, question, hits, self._config, instructions)
