import streamlit as st

from scripts.engine import is_local_dataset

# PREREQS
# curl -LsSf https://astral.sh/uv/install.sh | sh
# SYNC DEPENDENCIES
# uv sync
# LOAD
# uv run streamlit run streamlit_app.py
#
# DATA: data/<TYPE>/dashboard_export_<type>.parquet (or flat data/), else
# hf://datasets/jacobmgreer/in-sound/<TYPE>/. 
# 
# Macros in macros/ are synced from
# in-SOUND macros/bitmasks via in-SOUND scripts/sync_dashboard.py; do not edit here.

st.set_page_config(
    page_title="In-SOUNDS",
    layout="wide",
    initial_sidebar_state="collapsed",
)

pages = [
    st.Page("pages/artist.py", title="ARTISTS", url_path="artist", default=True),
    st.Page("pages/label.py", title="LABELS", url_path="label"),
    st.Page("pages/master.py", title="MASTERS", url_path="master"),
]

if is_local_dataset("RELEASE"):
    pages.append(st.Page("pages/release.py", title="RELEASES", url_path="release"))


pg = st.navigation(pages, position="top")
pg.run()
