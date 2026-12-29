"""Entry point that Streamlit runs."""

import streamlit as st

from autointel.ui import ask, overview, quality

st.set_page_config(page_title="AutoIntel AI", page_icon=":material/directions_car:", layout="wide")
st.navigation(
    [
        st.Page(ask.page, title="Ask", icon=":material/chat:", default=True),
        st.Page(overview.page, title="Overview", icon=":material/monitoring:", url_path="overview"),
        st.Page(quality.page, title="Test results", icon=":material/fact_check:", url_path="tests"),
    ],
    position="top",
).run()
