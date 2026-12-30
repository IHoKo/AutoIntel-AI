"""Assistant page: ask a question, see the answer and the exact quotes behind it."""

from typing import NamedTuple

import streamlit as st

from autointel.analytics.metrics import PERIODS
from autointel.api import schemas
from autointel.ui import charts, client, look, photos
from autointel.ui.text import LIMITS, export, heading, plain

EXAMPLES = (
    "How does Ford fix a flickering SYNC 3 screen?",
    "Did Ford Bronco Sport complaints rise recently?",
    "What do owners say about 2022 Toyota Tundra engine failures?",
)
MAX_BARS = 15
POPULAR = 8


class Turn(NamedTuple):
    question: str
    answer: schemas.Answer | None
    error: str


def show_source(source: schemas.Source) -> None:
    st.markdown(f"**\\[{source.number}\\] {plain(heading(source))}**")
    st.caption(plain(source.vehicles))
    if source.replaced_by:
        st.warning(
            f"Older version, replaced by {plain(source.replaced_by)}", icon=":material/history:"
        )
    for quote in source.quotes:
        st.markdown(f"> {plain(quote)}")
    if source.url:
        st.link_button("Open the source", source.url, icon=":material/open_in_new:")


def show_written(answer: schemas.WrittenAnswer) -> None:
    cited = [source for source in answer.sources if source.quotes]
    if answer.claims:
        for claim in answer.claims:
            marks = "".join(f"\\[{number}\\]" for number in claim.sources)
            note = " *(owner reports only, not verified)*" if claim.only_owners else ""
            st.markdown(f"- {plain(claim.text)} {marks}{note}")
        if answer.missing:
            st.markdown(f"**Not covered:** {plain(answer.missing)}")
        with st.expander(f"Sources and exact quotes ({len(cited)})", expanded=True):
            for source in cited:
                show_source(source)
    else:
        st.info("The evidence found does not answer this question.")
        if answer.missing:
            st.markdown(f"**Missing:** {plain(answer.missing)}")
    with st.expander("How this was made"):
        st.markdown(f"Vehicles searched: {plain(answer.vehicles)}")
        st.markdown(
            f"The {len(answer.sources)} best passages were given to {plain(answer.model)}, which"
            " wrote the answer. Code then checked that each quote really is in its source. It"
            " can't check that a quote is read correctly, so open the source for anything"
            " important."
        )
        if answer.removed_quotes:
            st.markdown(
                f"Removed: {answer.removed_quotes} quotes not found in their source, and"
                f" {answer.removed_claims} statements left without support."
            )
        unused = [source for source in answer.sources if not source.quotes]
        if unused:
            st.markdown("Searched but not used:")
            st.markdown("\n".join(f"- {plain(heading(source))}" for source in unused))


def show_count(answer: schemas.CountAnswer, key: str) -> None:
    st.markdown(f"### {plain(answer.headline)}")
    for line in answer.trend:
        if line.startswith("Unusual:"):
            st.warning(plain(line), icon=":material/trending_up:")
        else:
            st.markdown(plain(line))
    if answer.rows:
        if answer.group_by in PERIODS:
            monthly = answer.group_by == "month"
            figure = charts.over_time(answer.rows, answer.unfinished, monthly, charts.colours())
        else:
            figure = charts.ranked(answer.rows[:MAX_BARS], None, charts.colours())
        charts.draw(figure, f"chart-{key}", f"Chart of {answer.headline}")
        if answer.group_by not in PERIODS and len(answer.rows) > MAX_BARS:
            st.caption(f"{len(answer.rows) - MAX_BARS} smaller groups are in the table.")
        group = answer.group_by.replace("_", " ").replace("system", "component").capitalize()
        charts.table(answer.rows, group, answer.unfinished)
    with st.expander("How this was counted", expanded=True):
        st.markdown("\n".join(f"- {plain(line)}" for line in [*answer.facts, *answer.notes]))


def show_turn(turn: Turn, key: str) -> None:
    with st.chat_message("user", avatar=":material/person:"):
        st.markdown(plain(turn.question))
    with st.chat_message("assistant", avatar=":material/directions_car:"):
        answer = turn.answer
        if answer is None:
            st.error(turn.error)
            return
        if isinstance(answer, schemas.CannotCountAnswer):
            st.info(f"This can't be counted from the data. {plain(answer.reason)}")
        elif isinstance(answer, schemas.CountAnswer):
            show_count(answer, key)
        else:
            show_written(answer)
        st.download_button(
            "Save this answer",
            export(turn.question, answer),
            file_name="autointel-answer.md",
            mime="text/markdown",
            icon=":material/download:",
            key=f"save-{key}",
            on_click="ignore",
        )


def page() -> None:
    try:
        scope = client.get(schemas.Scope, "/v1/metadata/scope")
    except client.ApiError as error:
        st.error(str(error))
        return
    makes = sorted({vehicle.make.title() for vehicle in scope.vehicles})
    years = [year for vehicle in scope.vehicles for year in vehicle.years]
    turns: list[Turn] = st.session_state.setdefault("turns", [])
    look.banner(
        "What do owners, recalls and repair bulletins say?",
        f"Ask about {', '.join(makes[:-1])} or {makes[-1]} vehicles, model years {min(years)} to"
        f" {max(years)}. Every answer shows its sources.",
        height=150 if turns else 300,
    )
    # Inside a container the box sits under the banner. Later it is fixed to the bottom, which also
    # keeps the page scrolled to the newest answer.
    place = st if turns else st.container()
    asked = place.chat_input(
        "Name a vehicle and ask about a problem, a repair or a number",
        max_chars=scope.max_question_chars,
    )
    if not turns and not asked:
        st.subheader("Try a question", anchor=False)
        for column, example in zip(st.columns(len(EXAMPLES)), EXAMPLES, strict=True):
            if column.button(example, icon=":material/chat:", width="stretch", wrap=True):
                asked = example
        st.subheader("Or look at a popular vehicle", anchor=False)
        if look.gallery(photos.vehicles()[:POPULAR]):
            st.switch_page(st.session_state["overview"])
    for number, turn in enumerate(turns):
        show_turn(turn, str(number))
    if asked and asked.strip():
        # Fly.io sets this header itself, so a visitor can't choose it.
        visitor = st.context.headers.get("Fly-Client-IP") or ""
        with st.spinner("Searching and checking the sources..."):
            try:
                turn = Turn(asked, client.ask(asked, visitor), "")
            except client.ApiError as error:
                turn = Turn(asked, None, str(error))
        turns.append(turn)
        # Draw again from the start, so the examples go away.
        st.rerun()
    st.caption(
        f"Each question is answered on its own, so name the vehicle every time. NHTSA data"
        f" through {scope.data_through}. {LIMITS} Answers are written by a language"
        " model and can be wrong. Questions are sent to OpenAI."
    )
