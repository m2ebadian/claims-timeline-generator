# Streamlit entry point: uv run --env-file .env streamlit run frontend/frontend.py
#
# The UI reaches cases only through the backend (backend/client.py), so start the API first.
# API_URL points at another backend (default http://127.0.0.1:8000). DEMO_RUNS_DIR is a folder
# of saved CLI runs offered on the home page (default /demo-runs, mounted by compose.yaml).
# APP_PASSWORD puts a password screen in front of everything (gate.py); API_TOKEN must match the API's.
#
# The screens live next to this file: case_list.py (home), case_view.py (claim review),
# timeline_view.py (events and evidence), and review.py (the logic behind them, tested offline).

import streamlit as st

from case_list import render_home
from case_view import render_case
from gate import render_gate
from shared import PAGE_ICON, api, api_key_inputs, handle_logo_nav, inject_styles, ocr_toggle

st.set_page_config(page_title="Claims timeline generator", page_icon=PAGE_ICON, layout="wide")
inject_styles()
if not render_gate(st):  # APP_PASSWORD set: ask for it first (deployed app)
    st.stop()
handle_logo_nav()

if not api().health():
    st.error(f"Can't reach the backend at {api().base_url}.")
    st.markdown(
        "Start it, then click **Try again**:\n"
        "- Docker: `docker compose up -d`\n"
        "- Local: `uv run --env-file .env uvicorn backend.api:app` (set `API_URL` if it runs elsewhere)"
    )
    if st.button("Try again", type="primary"):
        st.rerun()
    st.stop()

ocr_toggle()
api_key_inputs()

# a document name links to ?case=...&doc=... (opened in a new browser tab): show that document alone
if st.query_params.get("doc") and st.query_params.get("case"):
    from case_view import render_document_page
    from review import parse_spans
    render_document_page(st.query_params["case"], st.query_params["doc"], parse_spans(st.query_params.get("hl")))
    st.stop()

if "view" not in st.session_state:
    st.session_state["view"] = "home"

if st.session_state["view"] == "case" and st.session_state.get("timeline_id"):
    render_case(st.session_state["timeline_id"])
else:
    st.session_state["view"] = "home"
    render_home()
