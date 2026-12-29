"""Test results page: how good the search, the answers and the counts are."""

import streamlit as st

from autointel.api import schemas
from autointel.ui import charts, client, look
from autointel.ui.text import plain

METHODS = {
    "baseline": "Simple search",
    "hybrid": "Improved search",
    "reranked": "Improved search + reranker",
}
RANGE_NOTE = (
    "The line around each dot shows where the true score probably lies (95% interval). It is wide"
    " because the test is small."
)


def name(method: str) -> str:
    return METHODS.get(method, method)


def describe_range(estimate: schemas.Estimate) -> str:
    return f"{estimate.low:.0%} to {estimate.high:.0%}"


def describe_gain(gain: schemas.Gain) -> str:
    text = (
        f"From {name(gain.before).lower()} to {name(gain.after).lower()}:"
        f" {gain.change * 100:+.0f} points (likely between {gain.low * 100:+.0f} and"
        f" {gain.high * 100:+.0f})."
    )
    if gain.low > 0 or gain.high < 0:
        return text
    return f"{text} This could be chance."


def show_top(results: schemas.Evaluations) -> None:
    columns = st.columns([1.6, 1, 1, 1], vertical_alignment="center")
    if results.search:
        best = results.search.methods[-1].top_5
        with columns[0]:
            look.big_number("Right source in the first five results", f"{best.share:.0%}")
    if answers := results.answers:
        columns[1].metric(
            "Statements fully supported", f"{answers.supported.share:.0%}", border=True
        )
        columns[2].metric(
            "Declined when it should",
            f"{answers.declined.count} of {answers.declined.total}",
            border=True,
        )
    if counts := results.counts:
        columns[3].metric(
            "Counts right", f"{counts.right.count} of {counts.right.total}", border=True
        )


def show_search(search: schemas.SearchQuality) -> None:
    with st.container(border=True, key="card-search"):
        st.subheader("Does the search find the right source?", anchor=False)
        st.caption(
            f"Share of {len(search.questions)} questions with a correct source in the first five"
            f" results. {RANGE_NOTE}"
        )
        rows = [(name(method.name), method.top_5) for method in search.methods]
        figure = charts.ranges(rows, charts.colours())
        charts.draw(figure, "search", "Share of questions answered in the top five per method")
        for gain in search.gains:
            st.markdown(f"- {plain(describe_gain(gain))}")
        with st.expander("Show as a table, with speed"):
            st.dataframe(
                {
                    "Method": [name(m.name) for m in search.methods],
                    "In first 5": [f"{m.top_5.share:.0%}" for m in search.methods],
                    "Likely range": [describe_range(m.top_5) for m in search.methods],
                    "In first 10": [f"{m.top_10.share:.0%}" for m in search.methods],
                    "Mean reciprocal rank": [f"{m.reciprocal_rank:.2f}" for m in search.methods],
                    "Typical time": [f"{m.timing.typical:.2f} s" for m in search.methods],
                    "Slow (95%)": [f"{m.timing.slow:.2f} s" for m in search.methods],
                },
                hide_index=True,
            )
            st.caption(
                "Mean reciprocal rank is 1.0 when the right source always comes first. Times leave"
                " out the short request that turns the question into numbers."
            )
        last = search.methods[-1].name
        misses = [q for q in search.questions if (q.ranks[last] or 99) > 5]
        with st.expander(f"Questions it still gets wrong ({len(misses)})"):
            for miss in misses:
                st.markdown(f"- {plain(miss.question)}")
            if not misses:
                st.markdown("None in this test.")
        with st.expander("Position of the right source for every question"):
            table: dict[str, list[str]] = {
                "Question": [q.question for q in search.questions],
                "About": [q.kind.capitalize() for q in search.questions],
            }
            for method in search.methods:
                positions = [q.ranks[method.name] for q in search.questions]
                table[name(method.name)] = [str(p) if p else "not in 10" for p in positions]
            st.dataframe(table, hide_index=True)


def show_answers(answers: schemas.AnswerQuality) -> None:
    with st.container(border=True, key="card-answers"):
        st.subheader("Are the written answers right?", anchor=False)
        st.caption(
            f"{answers.questions} questions, {answers.declined.total} of which can't be answered"
            f" from the data. A stronger model checked every statement against its source."
            f" {RANGE_NOTE}"
        )
        rows = [
            ("Answered when it should", answers.answered),
            ("Declined when it should", answers.declined),
            ("Statements fully supported", answers.supported),
            ("Expected facts mentioned", answers.facts),
        ]
        figure = charts.ranges(rows, charts.colours())
        charts.draw(figure, "answers", "Four scores for written answers")
        st.markdown(
            f"Of {answers.supported.total} statements, {answers.supported.count} were fully"
            f" supported by their source, {answers.partly} partly and {answers.unsupported} not at"
            " all."
        )
        if answers.failed:
            st.warning(f"{answers.failed} questions could not be scored.", icon=":material/error:")
        st.info(
            f"The checking model agreed with {answers.judge_right} of {answers.judge_checked}"
            " verdicts known in advance. No person has reviewed its verdicts on these answers.",
            icon=":material/info:",
        )
        with st.expander("Show as a table, with speed and cost"):
            st.dataframe(
                {
                    "Measure": [label for label, _ in rows],
                    "Result": [f"{e.count} of {e.total}" for _, e in rows],
                    "Share": [f"{e.share:.0%}" for _, e in rows],
                    "Likely range": [describe_range(e) for _, e in rows],
                },
                hide_index=True,
            )
            st.markdown(
                plain(
                    f"Writing took {answers.timing.typical:.1f} s for a typical question and"
                    f" {answers.timing.slow:.1f} s for a slow one (95%), and cost"
                    f" ${answers.cost_per_question:.5f} each with {answers.writer}."
                )
            )
        problems = len(answers.wrongly_answered) + len(answers.wrongly_declined)
        with st.expander(f"Wrongly answered or declined ({problems})"):
            for question in answers.wrongly_answered:
                st.markdown(f"- Should have declined: {plain(question)}")
            for question in answers.wrongly_declined:
                st.markdown(f"- Should have answered: {plain(question)}")
            st.caption(
                "This test covers written answers only. In the app, questions that ask for a number"
                " are counted instead."
            )
        with st.expander(f"Statements not fully supported ({len(answers.doubts)})"):
            for doubt in answers.doubts:
                st.markdown(f"**{plain(doubt.question)}**")
                st.markdown(f"> {plain(doubt.claim)}")
                st.markdown(f"{doubt.verdict.capitalize()}: {plain(doubt.reason)}")
        with st.expander(f"Expected facts not mentioned ({len(answers.missing_facts)})"):
            st.dataframe(
                {
                    "Question": [question for question, _ in answers.missing_facts],
                    "Fact": [fact for _, fact in answers.missing_facts],
                },
                hide_index=True,
            )


def show_counts(counts: schemas.CountQuality) -> None:
    with st.container(border=True, key="card-counts"):
        st.subheader("Are the counts right?", anchor=False)
        st.markdown(
            f"**{counts.right.count} of {counts.right.total}** questions gave the same number as"
            " separately written database queries, or were rightly refused or sent to the document"
            f" search. The true score is probably {plain(describe_range(counts.right))}."
        )
        st.caption(
            "This is one run. The model that reads the question can answer differently next time."
        )
        for question, problem in counts.wrong:
            st.markdown(f"- {plain(question)}: {plain(problem)}")


def page() -> None:
    look.banner(
        "How often is it right?",
        "Scores on questions with known answers, with every mistake listed. These are saved runs,"
        " so opening this page costs nothing.",
    )
    try:
        results = client.get(schemas.Evaluations, "/v1/evaluations")
    except client.ApiError as error:
        st.error(str(error))
        return
    runs = [run for run in (results.search, results.answers, results.counts) if run]
    if not runs:
        st.info("There are no saved test runs yet. The README explains how to make one.")
        return
    show_top(results)
    if results.search:
        show_search(results.search)
    if results.answers:
        show_answers(results.answers)
    if results.counts:
        show_counts(results.counts)
    days = sorted({f"{run.measured_at:%Y-%m-%d}" for run in runs})
    st.caption(
        f"Measured on {' and '.join(days)} (UTC). The questions were written from NHTSA records,"
        " so real questions may be harder."
    )
