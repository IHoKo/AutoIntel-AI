"""Entry point that Streamlit runs."""

import streamlit as st

from autointel.ui import ask, look, overview, quality

st.set_page_config(page_title="AutoIntel AI", page_icon=":material/directions_car:", layout="wide")
look.style()
pages = [
    st.Page(ask.page, title="Ask", icon=":material/chat:", default=True),
    st.Page(overview.page, title="Overview", icon=":material/monitoring:", url_path="overview"),
    st.Page(quality.page, title="Test results", icon=":material/fact_check:", url_path="tests"),
]
# The car cards on the first page lead to this one.
st.session_state["overview"] = pages[1]
st.navigation(pages, position="top").run()
look.credits()
