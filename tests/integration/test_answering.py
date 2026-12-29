import json
from pathlib import Path

import pytest

from autointel.answering.baseline import AnswerError, answer
from autointel.answering.draft import Draft
from autointel.cli import show
from autointel.core.settings import AnsweringConfig, EvaluationConfig
from autointel.documents.revisions import update_superseded
from autointel.evaluation.answers import (
    AnswerQuestion,
    Judge,
    JudgeCheck,
    Judgement,
    OverBudget,
    assess,
    summarise,
)
from autointel.evaluation.answers import load as load_file
from autointel.ingestion.sources import COMMUNICATIONS
from autointel.llm.structured import Outcome, Reply
from autointel.retrieval.dense import Hit
from autointel.retrieval.sources import describe
from autointel.storage.db import Connection
from tests.integration.test_documents import bulletin
from tests.integration.test_other_sources import load

CONFIG = AnsweringConfig(
    passages=5, baseline_passages=5, prompt="answer_v1", route_prompt="route_v1",
    model="fake", reasoning_effort="low", max_output_tokens=100, input_price=1, output_price=10,
)  # fmt: skip
HIT = Hit(1, "communication", "1", None, "Replace the brake booster.", 0.7)


class FakeWriter:
    model = "fake"

    def __init__(self, quote: str = "", outcome: Outcome = "ok") -> None:
        self.outcome: Outcome = outcome
        self.quote = quote
        self.content = ""

    def ask(self, instructions: str, content: str) -> Reply[Draft]:
        self.content = content
        evidence = [{"passage": 1, "quote": self.quote}]
        claims = [{"text": "Replace it.", "evidence": evidence}]
        draft = Draft.model_validate({"claims": claims, "missing": ""})
        return Reply(self.outcome, draft if self.outcome == "ok" else None, 1000, 100, 5)


@pytest.fixture
def stored(conn: Connection, tmp_path: Path) -> Connection:
    old, new = bulletin(1, "Old"), bulletin(2, "This bulletin supersedes 24-0001.")
    old[3:5], new[3:5] = ["TSB 24-0001", "20240101"], ["TSB 24-0002", "20240601"]
    load(conn, COMMUNICATIONS, tmp_path, "TSBS_RECEIVED_2025-2026.zip", [old, new])
    update_superseded(conn)
    return conn


def test_answer_cites_and_records_the_call(stored: Connection) -> None:
    writer = FakeWriter("Replace the brake booster")
    result = answer(stored, writer, "How is it fixed?", [HIT], CONFIG, "rules")
    assert [q.text for q in result.claims[0].quotes] == ["Replace the brake booster"]
    sent = json.loads(writer.content)["passages"][0]
    assert sent["date"] == "2024-01-01"
    assert "24-0002 (2024-06-01)" in sent["replaced_by"]
    assert sent["vehicles"]
    row = stored.execute("SELECT outcome, input_tokens, cost_usd::float FROM llm_call").fetchone()
    assert row == ("ok", 1000, 0.002)


def test_claims_from_complaints_alone_are_labelled(
    stored: Connection, capsys: pytest.CaptureFixture[str]
) -> None:
    result = answer(stored, FakeWriter("Replace the brake booster"), "?", [HIT], CONFIG, "rules")
    show(result)
    assert "not verified" not in capsys.readouterr().out
    _, source = result.passages[0]
    show(result._replace(passages=[(HIT._replace(source_type="complaint"), source)]))
    assert "not verified" in capsys.readouterr().out


def test_invented_quote_leaves_no_answer(stored: Connection) -> None:
    result = answer(stored, FakeWriter("Replace the engine now"), "?", [HIT], CONFIG, "rules")
    assert (result.claims, result.rejected_claims) == ([], 1)


def test_failed_reply_is_an_error_but_still_recorded(stored: Connection) -> None:
    with pytest.raises(AnswerError):
        answer(stored, FakeWriter(outcome="incomplete"), "?", [HIT], CONFIG, "rules")
    row = stored.execute("SELECT outcome FROM llm_call").fetchone()
    assert row == ("incomplete",)


def test_nothing_indexed_makes_no_paid_call(conn: Connection) -> None:
    writer = FakeWriter()
    assert answer(conn, writer, "?", [], CONFIG, "rules").claims == []
    assert writer.content == ""


def test_every_source_type_can_be_described(conn: Connection) -> None:
    for kind in ("document", "communication", "recall", "investigation", "complaint"):
        with pytest.raises(LookupError):
            describe(conn, HIT._replace(source_type=kind, source_key="7"))


class FakeJudge:
    model = "fake"

    def __init__(self, verdicts: int = 1) -> None:
        self.verdicts = verdicts
        self.asked: list[dict[str, list[dict[str, object]]]] = []

    def ask(self, instructions: str, content: str) -> Reply[Judgement]:
        self.asked.append(json.loads(content))
        claims = [
            {"claim": n, "reason": "", "verdict": "partly"} for n in range(1, self.verdicts + 1)
        ]
        facts = [{"fact": f["fact"], "stated": True} for f in self.asked[-1]["facts"]]
        judgement = Judgement.model_validate({"claims": claims, "facts": facts})
        return Reply("ok", judgement, 1000, 100, 5)


JUDGING = EvaluationConfig(
    judge_model="fake", judge_prompt="judge_v1", reasoning_effort="low", max_output_tokens=100,
    input_price=1, output_price=10, workers=1, max_cost=0.003,
)  # fmt: skip
QUESTIONS = [
    AnswerQuestion(question="How?", expect="answer", facts=["Replace it"], sources=["1"]),
    AnswerQuestion(question="Why?", expect="decline"),
]


def test_answers_are_judged_against_the_full_passage(stored: Connection) -> None:
    good = answer(stored, FakeWriter("Replace the brake booster"), "?", [HIT], CONFIG, "rules")
    none = answer(stored, FakeWriter("not in the text"), "?", [HIT], CONFIG, "rules")
    model = FakeJudge()
    results = assess(QUESTIONS, [good, none], Judge(stored, model, JUDGING, "rules"))
    assert len(model.asked) == 1
    evidence = model.asked[0]["claims"][0]["evidence"]
    assert isinstance(evidence, list) and evidence[0]["text"] == HIT.text
    assert results[0].source_found
    assert summarise(results) == ((1, 1), (1, 1), (0, 1), (1, 1), (0, 1), (1, 1), (0, 2))


def test_failed_answers_are_counted_not_hidden(stored: Connection) -> None:
    judge = Judge(stored, FakeJudge(), JUDGING, "rules")
    results = assess(QUESTIONS[:1], [AnswerError("incomplete")], judge)
    assert results[0].error == "incomplete"
    assert summarise(results).failed == (1, 1)
    assert summarise(results).answered == (0, 0)


def test_judge_must_cover_every_claim_and_stay_in_budget(stored: Connection) -> None:
    claim: tuple[list[dict[str, object]], list[str]] = ([{"text": "x"}], [])
    reply = Judge(stored, FakeJudge(verdicts=2), JUDGING, "rules").judge([claim])
    assert reply == ["the judge did not give one verdict for each claim"]
    model = FakeJudge()
    with pytest.raises(OverBudget):
        Judge(stored, model, JUDGING, "rules").judge([claim] * 5)
    assert len(model.asked) == 2


def test_evaluation_files_are_valid() -> None:
    folder = Path(__file__).parents[2] / "evaluation"
    questions = load_file(folder / "answers.yaml", AnswerQuestion)
    assert {q.expect for q in questions} == {"answer", "decline"}
    checks = load_file(folder / "judge_checks.yaml", JudgeCheck)
    assert sum(c.supported for c in checks) == len(checks) / 2
