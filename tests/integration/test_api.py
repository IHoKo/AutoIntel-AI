from collections.abc import Iterator

import httpx2
import openai
import pytest
from fastapi.testclient import TestClient

from autointel.analytics.metrics import Query
from autointel.analytics.report import Report, build
from autointel.analytics.route import CannotCount, Request
from autointel.answering.baseline import Answer, AnswerError
from autointel.answering.citations import Claim, Quote
from autointel.api.app import create_app
from autointel.assistant import Assistant, Found
from autointel.core.settings import AppConfig, Settings
from autointel.retrieval.dense import Hit
from autointel.retrieval.sources import Source
from autointel.storage.db import Connection

LIMITS = AppConfig(
    daily_budget_usd=0.02, monthly_budget_usd=0.05, question_reserve_usd=0.01,
    questions_per_minute=5, questions_per_visitor_per_day=4, max_question_chars=60,
)  # fmt: skip


class FakeAssistant(Assistant):
    def __init__(self) -> None:
        self.asked: list[str] = []

    def ask(self, conn: Connection, question: str) -> Report | Found:
        self.asked.append(question)
        if question == "count":
            return build(conn, Request(Query(group_by="system"), False, []), "all")
        if question == "refuse":
            raise CannotCount("No states.")
        if question == "fail":
            raise AnswerError("the model's reply was incomplete")
        if question == "timeout":
            request = httpx2.Request("POST", "https://example.com")
            raise openai.APITimeoutError(request)
        if question == "crash":
            raise RuntimeError("secret detail")
        passages = [
            (Hit(7, "document", "1", 3, "text", 0.9), Source("TSB", None, None, "Edge", None)),
            (Hit(8, "complaint", "2", None, "text", 0.8), Source("ODI 2", None, None, "", None)),
        ]
        claims = [
            Claim("Replace it.", [Quote(1, "Replace the part"), Quote(2, "it broke again")]),
            Claim("It broke.", [Quote(2, "it broke again")]),
        ]
        return Found("Edge", Answer(claims, "", passages, 0, 0, "fake", 0.0))


@pytest.fixture
def assistant() -> FakeAssistant:
    return FakeAssistant()


@pytest.fixture
def api(stored: Connection, assistant: FakeAssistant) -> Iterator[TestClient]:
    app = create_app(Settings(), LIMITS, lambda settings: assistant)
    with TestClient(app, "http://localhost", raise_server_exceptions=False) as client:
        yield client


def test_filters_apply_to_every_number(api: TestClient) -> None:
    everything = api.get("/v1/analytics/totals").json()
    assert (everything["complaints"], everything["crashes"], everything["recalls"]) == (3, 2, 1)
    assert everything["investigations"] is None
    assert everything["data_through"] == "2024-03-15"
    edge = {"make": "FORD", "model": "EDGE"}
    assert api.get("/v1/analytics/totals", params=edge).json()["complaints"] == 2
    old = api.get("/v1/analytics/totals", params={"year_to": 2021}).json()
    assert old["complaints"] == 1
    steering = api.get("/v1/analytics/totals", params=edge | {"system": "STEERING"}).json()
    assert (steering["complaints"], steering["crashes"]) == (2, 1)


def test_trend_marks_the_unfinished_month(api: TestClient) -> None:
    trend = api.get("/v1/analytics/trends", params={"make": "FORD"}).json()
    assert [(m["label"], m["value"]) for m in trend["months"]] == [
        ("2024-01", 1), ("2024-02", 0), ("2024-03", 2),
    ]  # fmt: skip
    assert trend["unfinished"] == "2024-03"


def test_components_are_shares_of_all_complaints_even_with_one_chosen(api: TestClient) -> None:
    parts = api.get("/v1/analytics/components", params={"system": "ENGINE"}).json()
    assert parts["total"] == 3
    assert {p["label"]: round(p["share"], 2) for p in parts["components"]} == {
        "ENGINE": 0.67, "STEERING": 0.67,
    }  # fmt: skip


def test_a_vehicle_without_complaints_gives_empty_lists(api: TestClient) -> None:
    filters = {"make": "TOYOTA"}
    assert api.get("/v1/analytics/totals", params=filters).json()["complaints"] == 0
    assert api.get("/v1/analytics/components", params=filters).json()["components"] == []
    assert api.get("/v1/analytics/trends", params=filters).status_code == 200


@pytest.mark.parametrize("filters", [{"make": "BMW"}, {"system": "WINGS"}, {"year_from": "x"}])
def test_unknown_filters_are_refused(api: TestClient, filters: dict[str, str]) -> None:
    reply = api.get("/v1/analytics/totals", params=filters)
    error = reply.json()["error"]
    assert (reply.status_code, error["code"]) == (422, "invalid_request")
    assert error["request_id"] == reply.headers["X-Request-ID"]


def ask(
    api: TestClient, question: str, visitor: str = "192.0.2.1"
) -> tuple[int, dict[str, object]]:
    reply = api.post("/v1/ask", json={"question": question}, headers={"X-Visitor": visitor})
    return reply.status_code, reply.json()


def test_answers_carry_their_quotes_and_labels(api: TestClient) -> None:
    status, body = ask(api, "  why?  ")
    assert (status, body["kind"]) == (200, "written")
    assert body["claims"] == [
        {"text": "Replace it.", "sources": [1, 2], "only_owners": False},
        {"text": "It broke.", "sources": [2], "only_owners": True},
    ]
    sources = body["sources"]
    assert isinstance(sources, list)
    assert [s["quotes"] for s in sources] == [["Replace the part"], ["it broke again"]]
    assert sources[0]["page"] == 3


def test_counts_and_refusals_have_their_own_form(api: TestClient) -> None:
    status, body = ask(api, "count")
    assert (status, body["kind"], body["headline"]) == (200, "count", "3 complaints")
    status, body = ask(api, "refuse")
    assert (status, body["kind"], body["reason"]) == (200, "cannot_count", "No states.")


def test_failures_say_what_happened_but_not_secrets(api: TestClient) -> None:
    status, body = ask(api, "fail")
    assert status == 502 and "incomplete" in str(body)
    status, body = ask(api, "crash")
    assert status == 500 and "secret" not in str(body) and "request_id" in str(body)


def test_bad_questions_never_reach_the_model(api: TestClient, assistant: FakeAssistant) -> None:
    assert ask(api, "   ")[0] == 422
    assert ask(api, "x" * 61)[0] == 422
    assert assistant.asked == []


def test_daily_budget_stops_questions(
    api: TestClient, assistant: FakeAssistant, stored: Connection
) -> None:
    call = (
        "INSERT INTO llm_call (created_at, purpose, model, prompt, outcome, input_tokens,"
        " output_tokens, cost_usd, latency_ms) VALUES (now() - %s::interval, 'x', 'x', 'x', 'ok',"
        " 0, 0, 0.015, 0)"
    )
    stored.execute(call, ("25 hours",))
    stored.commit()
    assert ask(api, "why?")[0] == 200
    stored.execute(call, ("0 hours",))
    stored.commit()
    status, body = ask(api, "why?")
    assert status == 429 and "limit" in str(body)
    assert len(assistant.asked) == 1


def test_monthly_budget_stops_questions(stored: Connection, assistant: FakeAssistant) -> None:
    stored.execute(
        "INSERT INTO llm_call (purpose, model, prompt, outcome, input_tokens, output_tokens,"
        " cost_usd, latency_ms) VALUES ('x', 'x', 'x', 'ok', 0, 0, 0.045, 0)"
    )
    stored.commit()
    limits = LIMITS.model_copy(update={"daily_budget_usd": 1.0})
    with TestClient(create_app(Settings(), limits, lambda s: assistant), "http://localhost") as api:
        status, body = ask(api, "why?")
    assert status == 429 and "month" in str(body)
    assert assistant.asked == []


def test_a_lost_connection_counts_as_the_most_a_question_can_cost(
    api: TestClient, assistant: FakeAssistant
) -> None:
    assert [ask(api, "timeout")[0] for _ in range(3)] == [502, 502, 429]
    assert len(assistant.asked) == 2


def test_too_many_questions_are_refused(api: TestClient) -> None:
    statuses = [ask(api, "why?", f"192.0.2.{n}")[0] for n in range(6)]
    assert statuses == [200] * 5 + [429]


def test_one_visitor_cannot_use_up_the_day(api: TestClient) -> None:
    assert [ask(api, "why?")[0] for _ in range(4)] == [200] * 4
    status, body = ask(api, "why?")
    assert status == 429 and "You have asked 4" in str(body)


def test_charts_work_without_a_key(stored: Connection) -> None:
    app = create_app(Settings(), LIMITS, lambda settings: None)
    with TestClient(app, "http://localhost") as client:
        assert client.get("/ready").json() == {"database": True, "questions": False}
        assert client.get("/v1/analytics/totals").status_code == 200
        assert ask(client, "why?")[0] == 503


def test_other_host_names_are_refused(api: TestClient) -> None:
    assert api.get("/health", headers={"Host": "evil.example"}).status_code == 400


def test_missing_database_is_reported(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DATABASE_URL", "postgresql://x:x@127.0.0.1:1/x")
    app = create_app(Settings(), LIMITS, lambda settings: None)
    with TestClient(app, "http://localhost") as client:
        reply = client.get("/ready")
    assert reply.status_code == 503 and "Docker" in reply.json()["error"]["message"]
