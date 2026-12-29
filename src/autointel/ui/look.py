"""The parts that give every page the same look."""

from html import escape

import streamlit as st

from autointel.ui import photos
from autointel.ui.photos import Photo

_STYLE = """
<style>
[data-testid="stMainBlockContainer"] {max-width: 1180px; padding-top: 5.5rem;}
[data-testid="stBottomBlockContainer"] {max-width: 1180px;}
[class*="st-key-card"] {background: SURFACE; border-radius: 16px;}
[class*="st-key-car-"] {
    position: relative; overflow: hidden; gap: 0; background: SURFACE;
    border: 1px solid BORDER; border-radius: 16px;
    transition: transform .15s ease, box-shadow .15s ease;
}
[class*="st-key-car-"]:hover {transform: translateY(-3px); box-shadow: 0 10px 24px rgba(0,0,0,.18);}
[class*="st-key-car-"]:focus-within {outline: 2px solid ACCENT; outline-offset: 2px;}
[class*="st-key-car-"] img {
    display: block; width: 100%; aspect-ratio: 16 / 9; object-fit: cover;
}
[class*="st-key-car-"] button {
    border: 0; background: transparent; min-height: 3rem; position: static;
}
[class*="st-key-car-"] button p {font-weight: 600;}
/* The whole card is the button. */
[class*="st-key-car-"] [class*="st-key-pick-"] {position: static;}
[class*="st-key-car-"] button::after {content: ""; position: absolute; inset: 0;}
[data-testid="stMetric"] {background: SURFACE; border-radius: 16px;}
.banner {
    position: relative; overflow: hidden; border-radius: 20px; display: flex;
    align-items: flex-end; background-size: cover; background-position: center 60%;
}
.banner > div {padding: 1.75rem 2rem; max-width: 46rem; color: #fff;}
.banner h1 {
    margin: 0; padding: 0; color: #fff; font-size: clamp(1.7rem, 4vw, 2.6rem);
    line-height: 1.15; font-weight: 700; letter-spacing: -.02em;
}
.banner p {margin: .5rem 0 0; font-size: 1.05rem; line-height: 1.5; color: #fff;}
.banner small {
    position: absolute; top: .6rem; right: .9rem; color: #fff; font-size: .7rem;
    background: rgba(0,0,0,.45); padding: .1rem .5rem; border-radius: 99px;
}
.portrait img {
    display: block; width: 100%; aspect-ratio: 16 / 9; object-fit: cover; border-radius: 16px;
}
.portrait small {opacity: .75; font-size: .75rem;}
.big-label {font-size: .875rem; opacity: .75;}
.big {font-size: 3.25rem; font-weight: 700; line-height: 1.1; letter-spacing: -.02em;}
@media (max-width: 640px) {
    .st-key-gallery [data-testid="stHorizontalBlock"] {gap: .75rem;}
    .st-key-gallery [data-testid="stColumn"] {min-width: calc(50% - .5rem); flex: 1 1 0;}
}
@media (prefers-reduced-motion: reduce) {
    [class*="st-key-car-"] {transition: none;}
    [class*="st-key-car-"]:hover {transform: none;}
}
</style>
"""


def style() -> None:
    dark = st.context.theme.type == "dark"
    text = _STYLE.replace("SURFACE", "#191919" if dark else "#ffffff")
    text = text.replace("BORDER", "#303030" if dark else "#e7e7e7")
    st.html(text.replace("ACCENT", "#338ced" if dark else "#1b64be"))


def banner(title: str, text: str, height: int = 190) -> None:
    photo = photos.banner()
    # The dark layer keeps the white text readable on the photo.
    shade = "linear-gradient(90deg, rgba(0,0,0,.78), rgba(0,0,0,.45) 60%, rgba(0,0,0,.15))"
    st.html(
        f'<div class="banner" style="min-height:{height}px;'
        f"background-image:{shade},url('{photo.address}')\">"
        f"<div><h1>{escape(title)}</h1><p>{escape(text)}</p></div>"
        f"<small>{escape(photo.credit)}</small></div>"
    )


def big_number(label: str, value: str) -> None:
    st.html(f'<div class="big-label">{escape(label)}</div><div class="big">{escape(value)}</div>')


def portrait(photo: Photo) -> None:
    st.html(
        f'<div class="portrait"><img src="{photo.address}" alt="{escape(photo.name)}">'
        f"<small>{photo.year} model shown. {escape(photo.credit)}</small></div>"
    )


def _choose(photo: Photo) -> None:
    st.session_state["make"] = photo.make
    st.session_state[f"model-{photo.make}"] = photo.models[0]


def gallery(shown: list[Photo], columns: int = 4) -> bool:
    """Show vehicles as cards. Clicking one selects it in the filters of the Overview page."""
    clicked = False
    rows = st.container(key="gallery")
    for start in range(0, len(shown), columns):
        for column, photo in zip(
            rows.columns(columns), shown[start : start + columns], strict=False
        ):
            key = photo.file.removesuffix(".jpg")
            with column.container(key=f"car-{key}"):
                st.html(f'<img src="{photo.address}" alt="" loading="lazy">')
                clicked |= st.button(
                    photo.name,
                    key=f"pick-{key}",
                    type="tertiary",
                    width="stretch",
                    on_click=_choose,
                    args=(photo,),
                )
    return clicked


def credits() -> None:
    with st.expander("Photo credits"):
        lines = []
        for photo in photos.load():
            licence = (
                f"[{photo.license}]({photo.license_url})" if photo.license_url else photo.license
            )
            lines.append(f"- {photo.name}: [{photo.author}]({photo.source}), {licence}")
        st.markdown("\n".join(lines))
        st.caption(
            "From Wikimedia Commons. Cropped and made smaller; one licence plate was blurred. The"
            " photos show the model, not the vehicles in the complaints. This project is not"
            " connected to the manufacturers or NHTSA."
        )
