# Backend access, error messages and navigation used by both screens.

import json
import os
import urllib.request
from pathlib import Path

import streamlit as st

from backend import client, key_store
from backend.client import ApiError

ASSETS = Path(__file__).with_name("assets")
PAGE_ICON = ":material/view_timeline:"


# UI_THEME=editorial: the same screens in the Monochrome Editorial colours and fonts
# (assets/theme_editorial.css). UI_THEME=autoowners: Auto-Owners' blues (assets/theme_autoowners.css).
# Unset: the dark theme.
THEMES = {"editorial": "theme_editorial.css", "autoowners": "theme_autoowners.css"}
THEME_FONTS = {"editorial": "https://fonts.googleapis.com/css2?family=Unbounded:wght@300;400;500;600;700"
                             "&family=Montserrat:wght@400;500;600;700&family=JetBrains+Mono:wght@400;600&display=swap",
               "autoowners": "https://fonts.googleapis.com/css2?family=Source+Sans+3:wght@400;600;700&display=swap"}


# a theme listed here gets a "Dark mode" switch in the page header. Its dark stylesheet always loads after the
# light one, and its rules only apply while the switch (DARK_KEY) is checked, so the browser switches at once
DARK_THEMES = {"autoowners": "theme_autoowners_dark.css"}
DARK_KEY = "ui-dark-mode"

# the look picker: the saved choice wins over UI_THEME. A stylesheet needs its own widget palette, and
# Streamlit reads STREAMLIT_THEME_* once at start, so the picker only appears on a light start-up.
THEME_KEY = "ui-theme"
SAVED_KEY = "ui-theme-saved"
THEME_LABELS = {"editorial": "Editorial", "autoowners": "Auto-Owners"}


def ui_theme() -> str | None:
    name = (os.getenv("UI_THEME") or "").strip().lower()
    return name if name in THEMES else None


def palette_is_light() -> bool:
    """The CSS looks are written for the light widget palette; the default config is dark."""
    return (os.getenv("STREAMLIT_THEME_BASE") or "").strip().lower() == "light"


def resolve_theme(saved: str | None, env: str | None, light: bool) -> str | None:
    """The saved choice, else the start-up theme. None on a dark start-up: a light stylesheet over the
    dark palette is unreadable, so a saved look waits until the app starts light again."""
    if not light:
        return None
    return saved if saved in THEMES else (env if env in THEMES else None)


def theme_options() -> dict[str, str]:
    """The picker's choices; empty on a dark start-up, where the only correct look is the default."""
    return dict(THEME_LABELS) if palette_is_light() and ui_theme() else {}


def current_theme() -> str | None:
    return resolve_theme(st.session_state.get(THEME_KEY), ui_theme(), palette_is_light())


def seed_theme() -> None:
    """Once per session: read the saved look before the first stylesheet is drawn."""
    if THEME_KEY in st.session_state:
        return
    saved = None
    if theme_options():
        try:
            saved = api().config().get("theme")
        except ApiError:  # the page already says the backend is unreachable
            saved = None
    st.session_state[THEME_KEY] = resolve_theme(saved, ui_theme(), palette_is_light())
    st.session_state[SAVED_KEY] = saved if saved in THEMES else st.session_state[THEME_KEY]


def inject_styles() -> None:
    seed_theme()
    css = (ASSETS / "styles.css").read_text(encoding="utf-8")
    theme = current_theme()
    st.markdown(f"<style>{css}</style>", unsafe_allow_html=True)
    if theme:  # its own <style> after the base one, so its rules win
        theme_css = (ASSETS / THEMES[theme]).read_text(encoding="utf-8")
        if theme in DARK_THEMES:
            theme_css += "\n" + (ASSETS / DARK_THEMES[theme]).read_text(encoding="utf-8")
        st.html(f'<link rel="stylesheet" href="{THEME_FONTS[theme]}"><style>{theme_css}</style>')


def render_mode_toggle() -> None:
    """The look picker, and the light / dark switch for looks that have one. The dark CSS reacts to the
    switch itself (body:has(.st-key-ui-dark-mode input:checked)), so the colours change before the rerun.
    The widget keys keep the values in session state, so the next page draws the same look on again."""
    options = theme_options()
    if options:
        choice = st.selectbox("Look", list(options), key=THEME_KEY, format_func=options.get,
                              label_visibility="collapsed", width="stretch")
        if choice != st.session_state.get(SAVED_KEY):
            try:
                api().set_theme(choice)
            except ApiError as error:  # the look still applies; it just won't survive a restart
                st.error(explain(error, "save the look"))
            else:
                st.session_state[SAVED_KEY] = choice
                st.rerun()
    if current_theme() in DARK_THEMES:
        st.toggle("Dark mode", key=DARK_KEY,
                  help="Only the Auto-Owners look has a dark mode. The choice lasts until you close this "
                       "browser tab.")


@st.cache_resource
def api() -> client.ApiClient:
    # looked up through the module so tests can swap in their own client
    return client.ApiClient()


def explain(error: ApiError, doing: str) -> str:
    if error.status is None:
        return (f"Couldn't {doing}: the backend at {api().base_url} isn't answering. "
                "Start it (`docker compose up -d`, or `uv run uvicorn backend.api:app`) and try again.")
    if error.status == 404:
        return f"Couldn't {doing}: {error}. It may have been deleted; go back to the case list."
    if error.status == 413:
        return f"Couldn't {doing}: {error}. Upload smaller files or fewer at a time."
    if error.status == 502 and str(error).startswith("Pinecone"):
        # the backend prefixes every search-database error with "Pinecone:"
        return (f"Couldn't {doing}: the search database (Pinecone) refused the request: {error}. "
                "Check PINECONE_API_KEY and the plan's limits in the Pinecone console. "
                "Nothing saved was changed.")
    if error.status == 502:
        return (f"The model call failed, so the timeline wasn't generated: {error}. "
                "Check OPENROUTER_API_KEY and the model name, then try again. The previous timeline is unchanged.")
    if error.status == 400:
        return f"Couldn't {doing}: {error}"
    return (f"Couldn't {doing} (HTTP {error.status}): {error}. Try again; if it keeps failing, "
            "check the backend logs (`docker compose logs api`).")


def call(doing: str, action, *args, **kwargs):
    # For changes only. Most changes rerun the page, which would wipe an st.error shown here,
    # so a failure is kept in session state and shown after the rerun. A read that runs on
    # every page load must not use this: a failing read would rerun forever.
    try:
        return action(*args, **kwargs)
    except ApiError as error:
        st.session_state["flash"] = explain(error, doing)
        st.rerun()


def read(doing: str, action, *args, **kwargs):
    """For reads that run on every page load. Unlike call(), a failure shows an error here
    instead of rerunning the page forever."""
    try:
        return action(*args, **kwargs)
    except ApiError as error:
        st.error(explain(error, doing))
        return None


def show_flash() -> None:
    message = st.session_state.pop("flash", None)
    if message:
        st.error(message)


def open_case(case_id: str) -> None:
    st.session_state["timeline_id"] = case_id
    st.session_state["view"] = "case"
    st.rerun()


def go_home() -> None:
    st.session_state["view"] = "home"
    forget_case_list()  # counts may have changed on the case page
    st.rerun()


# ---------------------------------------------------------------------------
# Case list (issue #38): loaded once and kept for a short while, so typing in the search box or
# changing the sort doesn't call the backend on every keystroke. Any change clears it.
# ---------------------------------------------------------------------------
CASE_LIST_SECONDS = 20


def case_list() -> list[dict] | None:
    import time
    cached = st.session_state.get("case-list")
    if cached and time.time() - cached[0] < CASE_LIST_SECONDS:
        return cached[1]
    cases = read("load the cases", api().list_cases)
    if cases is not None:
        st.session_state["case-list"] = (time.time(), cases)
    return cases


def forget_case_list() -> None:
    st.session_state.pop("case-list", None)


def dev_tools_enabled() -> bool:
    """Issue #37: "Add a case from this computer" reads paths on the server, so only developers see it.
    UI_DEV_TOOLS=1 / 0 decides; unset, it is on locally and off when APP_PASSWORD is set (deployed app)."""
    value = os.getenv("UI_DEV_TOOLS")
    if value is not None and value.strip():
        return value.strip().lower() not in ("0", "false", "no", "off")
    return not os.getenv("APP_PASSWORD")


LOGO_FILE = ASSETS / "ao_logo.png"


@st.cache_data(show_spinner=False)
def logo_data_uri() -> str:
    """The Auto-Owners logo (assets/ao_logo.png, round, transparent corners) as an inline image.
    st.html can't serve a file, so the picture goes into the page as a data URI."""
    import base64
    return "data:image/png;base64," + base64.b64encode(LOGO_FILE.read_bytes()).decode("ascii")


def render_logo_link(width: int = 44) -> None:
    st.html(f'<a class="logo logo-img" href="?nav=home" target="_self" title="All cases" '
            f'style="width:{width}px;height:{width}px">'
            f'<img src="{logo_data_uri()}" alt="Auto-Owners" width="{width}" height="{width}"></a>')


# ---------------------------------------------------------------------------
# Model picker: suggestions from OpenRouter's public model list, so a typo is caught before a paid run
# ---------------------------------------------------------------------------
OPENROUTER_MODELS_URL = "https://openrouter.ai/api/v1/models"


@st.cache_data(ttl=3600, show_spinner=False)
def openrouter_models() -> list[str]:
    """Every model slug on OpenRouter, newest first; [] when the list can't be fetched (offline)."""
    try:
        request = urllib.request.Request(OPENROUTER_MODELS_URL, headers={"User-Agent": "claims-timeline-ui"})
        with urllib.request.urlopen(request, timeout=4) as response:
            data = json.load(response)["data"]
    except Exception:
        return []
    data.sort(key=lambda m: m.get("created") or 0, reverse=True)
    return [m["id"] for m in data if ":" not in m["id"] and not m["id"].startswith("~")]


def backend_default_model() -> str:
    """The model the backend uses when none is picked (GET /config), not the UI's own environment (#45)."""
    if "backend-default-model" not in st.session_state:
        try:
            st.session_state["backend-default-model"] = api().config().get("default_model") or ""
        except ApiError:
            return ""
    return st.session_state["backend-default-model"]


def model_picker(key: str, label: str = "Model") -> str | None:
    """A searchable model box. Blank = the backend's TIMELINE_EXTRACTION_MODEL. Any slug can be
    typed; one that isn't on OpenRouter's list gets a warning. Returns the slug or None."""
    env = backend_default_model()
    live = openrouter_models()
    options = [""] + ([env] if env else []) + [m for m in live if m != env]
    choice = st.selectbox(
        label, options, key=key, accept_new_options=True, filter_mode="contains",
        format_func=lambda m: m or (f"Backend default ({env})" if env else "Backend default (TIMELINE_EXTRACTION_MODEL)"),
        help="Type to search OpenRouter's models, or type any slug. Blank uses the backend's setting.",
    )
    choice = (choice or "").strip()
    if choice and live and choice not in live:
        st.warning(f"`{choice}` isn't on OpenRouter's model list. Check the spelling before you run: "
                   "a wrong name fails every document.")
    return choice or None


def ocr_toggle() -> None:
    """Issue #19: OCR is off by default; the reviewer turns it on here and the backend keeps the choice."""
    with st.sidebar:
        settings = read("read the backend settings", api().config)
        if settings is None:
            return
        enabled = bool(settings.get("ocr"))
        if not enabled:
            st.warning("OCR is off: images and scanned pages are read as empty documents. "
                       "Turn it on below before uploading them; a file uploaded with OCR off has "
                       "to be removed and uploaded again.")
        choice = st.toggle("Read images and scanned pages (OCR)", value=enabled,
                           help="Off by default. The backend saves this choice, so it stays on after a restart.")
        if choice != enabled:
            try:
                api().set_ocr(choice)
            except ApiError as error:  # no rerun: a failing save must not loop
                st.error(explain(error, "save the OCR setting"))
            else:
                st.rerun()


def api_key_inputs() -> None:
    """The reviewer's own API keys, kept in Streamlit secrets so they survive a restart."""
    with st.sidebar:
        saved = key_store.load()
        with st.expander("API keys", expanded=not all(saved.values())):
            with st.form("api-keys"):
                openrouter = st.text_input("OpenRouter API key", value=saved["OPENROUTER_API_KEY"],
                                           type="password")
                endpoint = st.text_input("Azure Document Intelligence endpoint",
                                         value=saved["AZURE_DOCINTEL_ENDPOINT"])
                azure = st.text_input("Azure Document Intelligence key", value=saved["AZURE_DOCINTEL_KEY"],
                                      type="password")
                pinecone = st.text_input("Pinecone API key", value=saved["PINECONE_API_KEY"],
                                         type="password")
                if st.form_submit_button("Save keys"):
                    key_store.save({
                        "OPENROUTER_API_KEY": openrouter.strip(),
                        "AZURE_DOCINTEL_ENDPOINT": endpoint.strip(),
                        "AZURE_DOCINTEL_KEY": azure.strip(),
                        "PINECONE_API_KEY": pinecone.strip(),
                    })
                    st.success("Keys saved.")


def handle_logo_nav() -> None:
    # the logo link puts ?nav=home in the URL
    if st.query_params.get("nav") == "home":
        st.session_state["view"] = "home"
        st.query_params.clear()
        st.rerun()


# ---------------------------------------------------------------------------
# Uploads (sidebar and the New case dialog)
# ---------------------------------------------------------------------------
ALLOWED_EXTENSIONS = ["txt", "pdf", "docx", "csv", "jpg", "jpeg", "png", "tif", "tiff", "bmp", "zip"]


def upload_summary(report: dict) -> list[tuple[str, str]]:
    from review import plural
    lines = []
    if report["loaded"]:
        lines.append(("success", f"Loaded {plural(len(report['loaded']), 'file')}."))
    for item in report["failed"]:
        lines.append(("error", f"{item['filename']}: {item['reason']}"))
    for item in report["warnings"]:
        lines.append(("warning", f"{item['filename']}: {item['message']}"))
    for gap in report["incomplete_coverage"]:
        what = "needs OCR" if gap["needs_ocr"] else f"text {gap['text_coverage']}"
        lines.append(("warning", f"{gap['filename']}: {what}"))
    return lines


def send_uploads(case_id: str, files: list[tuple[str, bytes]], folder: list[tuple[str, bytes]] | None = None,
                 has_header: bool | None = True, skip_readme: bool = True) -> None:
    """Upload files (a .zip becomes one source per document) and a picked folder (sent as one zip).
    The report is shown on the case page after the rerun."""
    from review import drop_readmes, folder_to_zip, plural
    files = list(files)
    if folder:
        files.append(folder_to_zip(folder))
    skipped: list[str] = []
    if skip_readme:
        files, skipped = drop_readmes(files)
    lines = []
    if files:
        report = call("upload the files", api().upload, case_id, files, has_header)
        if report is not None:
            lines = upload_summary(report)
    if skipped:
        shown = ", ".join(skipped[:4]) + (f" and {len(skipped) - 4} more" if len(skipped) > 4 else "")
        lines.append(("info", f"Left out {plural(len(skipped), 'README file')}: {shown}"))
    st.session_state[f"upload-report-{case_id}"] = lines
