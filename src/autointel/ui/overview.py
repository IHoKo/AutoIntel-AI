"""Overview page: totals, complaints over time, and components."""

import streamlit as st

from autointel.api import schemas
from autointel.ui import charts, client, look, photos
from autointel.ui.text import LIMITS, name, plain

TOP_COMPONENTS = 12
GALLERY = 4

Choice = dict[str, str | int | None]


def choose(scope: schemas.Scope) -> Choice:
    """One row of filters that applies to everything below it."""
    makes = sorted({vehicle.make for vehicle in scope.vehicles})
    years = sorted({year for vehicle in scope.vehicles for year in vehicle.years})
    columns = st.columns([1, 1.3, 1.5, 1.4])
    make = columns[0].selectbox(
        "Make", makes, index=None, placeholder="All makes", format_func=str.title, key="make"
    )
    models = [vehicle.model for vehicle in scope.vehicles if vehicle.make == make]
    model = columns[1].selectbox(
        "Model",
        models,
        index=None,
        placeholder="All models" if make else "Choose a make first",
        disabled=make is None,
        key=f"model-{make}",
    )
    first, last = columns[2].select_slider(
        "Model years", years, value=(years[0], years[-1]), key="years"
    )
    system = columns[3].selectbox(
        "Component",
        scope.systems,
        index=None,
        placeholder="All components",
        format_func=name,
        key="system",
    )
    return {
        "make": make,
        "model": model if make else None,
        "year_from": first if first != years[0] else None,
        "year_to": last if last != years[-1] else None,
        "system": system,
    }


def loaded(number: int | None) -> str:
    return "Not loaded" if number is None else f"{number:,}"


def show_totals(totals: schemas.Totals, photo: photos.Photo | None) -> None:
    others = [
        ("Report a crash", f"{totals.crashes:,}"),
        ("Report a fire", f"{totals.fires:,}"),
        ("Recalls", loaded(totals.recalls)),
        ("Investigations", loaded(totals.investigations)),
    ]
    if photo is None:
        columns = st.columns([1.4, 1, 1, 1, 1], vertical_alignment="center")
        with columns[0]:
            look.big_number("Complaints", f"{totals.complaints:,}")
        places = columns[1:]
    else:
        left, right = st.columns([1.1, 1], gap="large", vertical_alignment="center")
        with left:
            look.portrait(photo)
        with right:
            st.subheader(photo.name, anchor=False)
            look.big_number("Complaints", f"{totals.complaints:,}")
            places = [*st.columns(2), *st.columns(2)]
    for place, (label, value) in zip(places, others, strict=True):
        place.metric(label, value, border=True)


def show_trend(trend: schemas.Trend) -> None:
    with st.container(border=True, key="card-trend"):
        st.subheader("Complaints received per month", anchor=False)
        for line in trend.summary:
            if line.startswith("Unusual:"):
                st.warning(plain(line), icon=":material/trending_up:")
            else:
                st.markdown(plain(line))
        figure = charts.over_time(trend.months, trend.unfinished, True, charts.colours())
        charts.draw(figure, "trend", "Line chart of complaints received per month")
        charts.table(trend.months, "Month", trend.unfinished)


def show_components(parts: schemas.Components, system: str | None) -> None:
    with st.container(border=True, key="card-parts"):
        st.subheader("Which parts the complaints are about", anchor=False)
        st.caption(
            f"Share of the {parts.total:,} complaints for the chosen vehicles. One complaint can"
            " name several parts, so the shares add up to more than 100%."
        )
        shown = parts.components[:TOP_COMPONENTS]
        # Keep the chosen component visible even when it is rare.
        shown += [p for p in parts.components[TOP_COMPONENTS:] if p.label == system]
        figure = charts.ranked(shown, system, charts.colours())
        charts.draw(figure, "components", "Bar chart of the share of complaints per component")
        if len(parts.components) > len(shown):
            hidden = len(parts.components) - len(shown)
            st.caption(f"{hidden} smaller groups are in the table.")
        charts.table(parts.components, "Component")


def page() -> None:
    look.banner(
        "Complaints at a glance",
        "What owners report to NHTSA, over time and by part. Choose a vehicle to look closer.",
    )
    try:
        scope = client.get(schemas.Scope, "/v1/metadata/scope")
    except client.ApiError as error:
        st.error(str(error))
        return
    choice = choose(scope)
    try:
        totals = client.get(schemas.Totals, "/v1/analytics/totals", **choice)
        if totals.complaints:
            trend = client.get(schemas.Trend, "/v1/analytics/trends", **choice)
            parts = client.get(schemas.Components, "/v1/analytics/components", **choice)
        fresh = client.get(schemas.Freshness, "/v1/metadata/freshness")
    except client.ApiError as error:
        st.error(str(error))
        return
    make, model = choice["make"], choice["model"]
    show_totals(totals, photos.find(str(make), str(model)) if model else None)
    if not model and (cars := photos.vehicles(str(make) if make else None)):
        look.gallery(cars[:GALLERY])
    if totals.complaints:
        show_trend(trend)
        system = choice["system"]
        show_components(parts, str(system) if system else None)
    else:
        st.info("There are no complaints for this choice.")
    st.caption(f"NHTSA data through {scope.data_through}. {LIMITS}")
    with st.expander("Where the data comes from"):
        st.dataframe(
            {
                "Source": [source.source.capitalize() for source in fresh.sources],
                "Records": [source.records for source in fresh.sources],
                "Downloaded": [source.snapshot for source in fresh.sources],
            },
            hide_index=True,
        )
