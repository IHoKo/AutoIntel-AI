"""Summarise the saved test runs."""

from itertools import pairwise
from pathlib import Path

import numpy as np

from autointel.api.schemas import (
    AnswerQuality,
    CountQuality,
    Doubt,
    Estimate,
    Evaluations,
    Gain,
    SearchMethod,
    SearchPosition,
    SearchQuality,
    Timing,
)
from autointel.evaluation import uncertainty
from autointel.evaluation.answers import summarise
from autointel.evaluation.results import AnswerRun, CountRun, SearchRun, load
from autointel.evaluation.search import summarise as summarise_ranks


def load_quality(folder: Path) -> Evaluations:
    search = load(folder, "search", SearchRun)
    answers = load(folder, "answers", AnswerRun)
    counts = load(folder, "counts", CountRun)
    return Evaluations(
        search=search_quality(search) if search else None,
        answers=answer_quality(answers) if answers else None,
        counts=count_quality(counts) if counts else None,
    )


def _estimate(count: int, total: int) -> Estimate:
    low, high = uncertainty.proportion(count, total)
    return Estimate(count=count, total=total, low=low, high=high)


def _grouped(counts: list[tuple[int, int]]) -> Estimate:
    count, total = sum(c for c, _ in counts), sum(t for _, t in counts)
    # Drawing again from a perfect or empty score always gives the same, which hides the doubt.
    if count in (0, total):
        return _estimate(count, total)
    low, high = uncertainty.grouped(counts)
    return Estimate(count=count, total=total, low=low, high=high)


def _timing(seconds: list[float]) -> Timing:
    typical, slow = np.percentile(seconds or [0.0], [50, 95])
    return Timing(typical=float(typical), slow=float(slow))


def search_quality(run: SearchRun) -> SearchQuality:
    ranks = {name: [q.ranks[name] for q in run.questions] for name in run.seconds}
    in_5 = {name: [r is not None and r <= 5 for r in found] for name, found in ranks.items()}
    methods = []
    for name, found in ranks.items():
        in_10 = sum(r is not None and r <= 10 for r in found)
        methods.append(
            SearchMethod(
                name=name,
                top_5=_estimate(sum(in_5[name]), len(found)),
                top_10=_estimate(in_10, len(found)),
                reciprocal_rank=summarise_ranks(found).reciprocal_rank,
                timing=_timing(run.seconds[name]),
            )
        )
    gains = []
    for before, after in pairwise(ranks):
        low, high = uncertainty.difference(in_5[before], in_5[after])
        change = (sum(in_5[after]) - sum(in_5[before])) / len(run.questions)
        gains.append(Gain(before=before, after=after, change=change, low=low, high=high))
    return SearchQuality(
        measured_at=run.measured_at,
        methods=methods,
        gains=gains,
        questions=[SearchPosition.model_validate(q.model_dump()) for q in run.questions],
    )


def answer_quality(run: AnswerRun) -> AnswerQuality:
    summary = summarise(run.results)
    checked = [r for r in run.results if not r.error]
    answerable = [r for r in checked if r.expect == "answer"]
    verdicts = [[claim["verdict"] for claim in r.claims] for r in checked]
    stated = [[bool(fact["stated"]) for fact in r.facts] for r in answerable]
    return AnswerQuality(
        measured_at=run.measured_at,
        questions=len(run.results),
        failed=summary.failed[0],
        writer=run.writer,
        judge=run.judge,
        judge_right=run.judge_right,
        judge_checked=run.judge_checked,
        answered=_estimate(*summary.answered),
        declined=_estimate(*summary.declined),
        supported=_grouped([(v.count("supported"), len(v)) for v in verdicts]),
        partly=summary.partly[0],
        unsupported=summary.unsupported[0],
        facts=_grouped([(sum(s), len(s)) for s in stated]),
        doubts=[
            Doubt(
                question=r.question,
                claim=str(claim["text"]),
                verdict=str(claim["verdict"]),
                reason=str(claim["reason"]),
            )
            for r in checked
            for claim in r.claims
            if claim["verdict"] != "supported"
        ],
        missing_facts=[
            (r.question, str(fact["fact"]))
            for r in answerable
            for fact in r.facts
            if not fact["stated"]
        ],  # fmt: skip
        wrongly_answered=[r.question for r in checked if r.expect == "decline" and r.claims],
        wrongly_declined=[r.question for r in answerable if not r.claims],
        timing=_timing(run.seconds),
        cost_per_question=run.writer_cost_usd / max(len(run.seconds), 1),
    )


def count_quality(run: CountRun) -> CountQuality:
    wrong = [(q.question, q.problem) for q in run.questions if q.problem]
    return CountQuality(
        measured_at=run.measured_at,
        model=run.model,
        right=_estimate(len(run.questions) - len(wrong), len(run.questions)),
        wrong=wrong,
    )
