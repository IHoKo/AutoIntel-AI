from pathlib import Path

import pytest

from autointel.api.quality import answer_quality, load_quality, search_quality
from autointel.evaluation.answers import Result
from autointel.evaluation.results import (
    AnswerRun,
    SearchQuestion,
    SearchRun,
    save,
    without_passages,
)
from autointel.evaluation.uncertainty import difference, grouped, proportion


def claim(verdict: str) -> dict[str, object]:
    return {
        "text": "It stalls.", "verdict": verdict, "reason": "r", "quotes": ["q"],
        "evidence": [{"source": "Recall 1", "text": "long passage"}],
    }  # fmt: skip


def run(results: list[Result]) -> AnswerRun:
    return AnswerRun(
        writer="w", prompt="p", judge="j", judge_prompt="p", judge_right=1, judge_checked=1,
        writer_cost_usd=0.01, judge_cost_usd=0.1, seconds=[1.0, 3.0], results=results,
    )  # fmt: skip


def test_wilson_interval_matches_known_values() -> None:
    assert proportion(8, 10) == pytest.approx((0.4902, 0.9433), abs=1e-3)
    low, high = proportion(20, 20)
    assert (round(low, 3), high) == (0.839, 1.0)
    assert proportion(0, 0) == (0.0, 1.0)


def test_paired_difference_separates_real_change_from_chance() -> None:
    same = [True, False] * 20
    assert difference(same, same) == (0.0, 0.0)
    assert difference([False] * 20 + [True] * 20, [True] * 40).low > 0.2
    # One question better and one worse says nothing.
    low, high = difference([True, False, True, True], [False, True, True, True])
    assert low < 0 < high


def test_claims_from_one_answer_are_not_counted_as_independent() -> None:
    together = grouped([(10, 10), (0, 10)] * 5)
    spread = grouped([(1, 1), (0, 1)] * 50)
    assert together.high - together.low > spread.high - spread.low


def test_search_scores_and_gains() -> None:
    questions = [
        SearchQuestion(question=f"q{i}", kind="recall", ranks={"old": old, "new": new})
        for i, (old, new) in enumerate([(None, 1), (7, 2), (1, 1), (3, None)])
    ]
    quality = search_quality(
        SearchRun(questions=questions, seconds={"old": [1, 1, 1, 1], "new": [1, 2, 3, 4]})
    )
    old, new = quality.methods
    assert (old.top_5.count, old.top_10.count, new.top_5.count) == (2, 3, 3)
    assert new.timing.typical == 2.5
    assert quality.gains[0].change == 0.25 and quality.gains[0].low < 0


def test_answer_scores_list_every_failure() -> None:
    quality = answer_quality(
        run([
            Result(question="a", expect="answer", claims=[claim("supported"), claim("partly")],
                facts=[{"fact": "f1", "stated": True}, {"fact": "f2", "stated": False}]),
            Result(question="b", expect="answer", facts=[{"fact": "f3", "stated": False}]),
            Result(question="c", expect="decline", claims=[claim("unsupported")]),
            Result(question="d", expect="decline", error="refused"),
        ])
    )  # fmt: skip
    assert (quality.supported.count, quality.supported.total) == (1, 3)
    assert [d.question for d in quality.doubts] == ["a", "c"]
    assert quality.missing_facts == [("a", "f2"), ("b", "f3")]
    assert (quality.wrongly_answered, quality.wrongly_declined) == (["c"], ["b"])
    assert (quality.failed, quality.cost_per_question) == (1, 0.005)


def test_a_perfect_score_still_has_a_range() -> None:
    results = [Result(question="a", expect="answer", claims=[claim("supported")] * 3)]
    assert answer_quality(run(results)).supported.low < 0.5


def test_runs_are_saved_without_passages(tmp_path: Path) -> None:
    original = [Result(question="a", expect="answer", claims=[claim("supported")])]
    path = save(tmp_path, "answers", run(without_passages(original)))
    assert "long passage" not in path.read_text() and "Recall 1" in path.read_text()
    assert original[0].claims[0] == claim("supported")
    quality = load_quality(tmp_path)
    assert quality.answers and quality.search is None and quality.counts is None
