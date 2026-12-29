"""The two chart forms used in the app, in one style for light and dark."""

from typing import NamedTuple

import pandas as pd
import plotly.graph_objects as go
import streamlit as st

from autointel.api.schemas import Count
from autointel.ui.text import name


class Colours(NamedTuple):
    surface: str
    ink: str
    muted: str
    grid: str
    axis: str
    series: str
    # For bars that are only there for comparison.
    context: str


LIGHT = Colours("#ffffff", "#191919", "#666666", "#e7e7e7", "#c2c2c2", "#257de0", "#c2c2c2")
DARK = Colours("#191919", "#efefef", "#9c9c9c", "#303030", "#474747", "#338ced", "#5c5c5c")
_FONT = "system-ui, -apple-system, 'Segoe UI', sans-serif"
_BAR_ROW = 34


def colours() -> Colours:
    return DARK if st.context.theme.type == "dark" else LIGHT


def _figure(c: Colours, height: int) -> go.Figure:
    figure = go.Figure()
    figure.update_layout(
        height=height,
        margin={"l": 0, "r": 8, "t": 12, "b": 0},
        paper_bgcolor=c.surface,
        plot_bgcolor=c.surface,
        font={"family": _FONT, "size": 13, "color": c.muted},
        hoverlabel={
            "bgcolor": c.surface,
            "bordercolor": c.axis,
            "font": {"family": _FONT, "color": c.ink},
        },
        showlegend=False,
    )
    return figure


def over_time(rows: list[Count], unfinished: str | None, monthly: bool, c: Colours) -> go.Figure:
    """A line of finished periods. The unfinished one is a separate open dot."""
    dated = [row for row in rows if row.label != "no date"]
    done = [row for row in dated if row.label != unfinished]
    figure = _figure(c, 300)
    figure.add_scatter(
        x=[row.label for row in done],
        y=[row.value for row in done],
        mode="lines" if len(done) > 1 else "markers",
        line={"color": c.series, "width": 2, "shape": "linear"},
        marker={"color": c.series, "size": 8},
        hovertemplate="<b>%{y:,}</b><extra></extra>",
    )
    for row in dated:
        if row.label == unfinished:
            figure.add_scatter(
                x=[row.label],
                y=[row.value],
                mode="markers+text",
                marker={"color": c.surface, "size": 9, "line": {"color": c.series, "width": 2}},
                text=[f"{row.value:,} so far "],
                textposition="middle left",
                textfont={"color": c.ink},
                hovertemplate="<b>%{y:,}</b>, not over yet<extra></extra>",
            )
    top = max((row.value for row in dated), default=0)
    figure.update_yaxes(
        range=[0, max(top * 1.1, 4)],
        tickformat=",d",
        nticks=5,
        gridcolor=c.grid,
        zeroline=False,
        automargin=True,
    )
    figure.update_xaxes(
        type="date" if monthly else "category",
        showgrid=False,
        linecolor=c.axis,
        showspikes=True,
        spikemode="across",
        spikethickness=1,
        spikedash="solid",
        spikecolor=c.axis,
        tickformat="%b<br>%Y" if monthly else None,
        nticks=8,
        hoverformat="%B %Y" if monthly else None,
        automargin=True,
    )
    figure.update_layout(hovermode="x unified")
    return figure


def ranked(rows: list[Count], chosen: str | None, c: Colours) -> go.Figure:
    """Bars from most to least. With `chosen`, that bar stands out and the others are grey."""
    shares = all(row.share is not None for row in rows)
    values = [row.share if row.share is not None else row.value for row in rows]
    figure = _figure(c, _BAR_ROW * len(rows) + 16)
    figure.add_bar(
        x=values,
        y=[name(row.label) for row in rows],
        orientation="h",
        marker={
            "color": [c.series if chosen in (None, row.label) else c.context for row in rows],
            "cornerradius": 4,
        },
        text=[f"{value:.1%}" if shares else f"{value:,}" for value in values],
        textposition="outside",
        textfont={"color": c.ink},
        cliponaxis=False,
        customdata=[row.value for row in rows],
        hovertemplate="%{y}<br><b>%{customdata:,}</b> records<extra></extra>",
    )
    # Room on the right for the longest number, also on a phone.
    figure.update_layout(bargap=0.42, margin_r=56)
    # Every bar carries its number, so the value axis would only repeat it.
    figure.update_xaxes(visible=False, range=[0, max(values, default=1) or 1])
    figure.update_yaxes(
        autorange="reversed", ticks="", ticklabelstandoff=8, linecolor=c.axis, automargin=True
    )
    return figure


def draw(figure: go.Figure, key: str, alt: str) -> None:
    st.plotly_chart(figure, theme=None, key=key, alt=alt, config={"displayModeBar": False})


def table(rows: list[Count], heading: str, unfinished: str | None = None) -> None:
    """The same numbers as the chart, for reading or copying."""
    content = {
        heading: [
            f"{name(row.label)} (incomplete)" if row.label == unfinished else name(row.label)
            for row in rows
        ],
        "Number": [row.value for row in rows],
    }
    frame = pd.DataFrame(content)
    if rows and all(row.share is not None for row in rows):
        frame["Share"] = [f"{row.share:.1%}" for row in rows]
    with st.expander("Show as a table"):
        st.dataframe(frame, hide_index=True)
