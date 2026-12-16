"""Design 6 — Monochrome Editorial: claim timelines as a presentation deck.

Gallery-grey pages, giant type and black pills, built to put on a projector.
The look follows the "Claims Timeline UI Designs" deck (page 12): Unbounded +
Montserrat, light, with three color variations (Graphite, Ink blue, Oxblood).

- Home: a hero ("Every claim, on the record"), a numbered index of case files
  (01, 02, 03 …), "impact in numbers" and the cases with events to review.
- Case: Slides mode (Cover → Key facts → Timeline → Evidence → Data, step with
  the buttons or the ← / → keys) or Scroll mode (everything on one page).
  - Key facts: the loss, documents read, money paid, things to review, then a
    results strip (events, days covered, average confidence).
  - Timeline: a table of contents with huge day numbers.
  - Evidence spotlight: pick an event, see its proof and the full source side by side.

Everything that talks to the backend lives in core.py (shared with
paper_timeline.py); this file only decides how the pages look.

Run (inside the project, backend running):
    uv run --env-file .env streamlit run frontend/designs/editorial.py --server.port 8606
Run (no project, demo cases):
    uv run --python 3.12 --with streamlit==1.67.0 streamlit run editorial.py
"""

from __future__ import annotations

import json

import streamlit as st

import core
from core import esc

SLIDES = ["Cover", "Key facts", "Timeline", "Evidence", "Data"]
MODES = ["Scroll", "Slides"]
VARIANTS = [("Graphite", "#161616", "#3b3b3b"), ("Ink blue", "#1f3a8a", "#3d5bb8"), ("Oxblood", "#6e1c25", "#9b2f3a")]
TYPE_COLORS = {"loss": "#b8324a", "contact": "#2f5fa8", "inspection": "#a8641c", "estimate": "#6f45b5",
               "repair": "#16806f", "payment": "#2d7d43", "decision": "#8a6d00", "other": "#5c6470"}
WEEKDAYS = ["MON", "TUE", "WED", "THU", "FRI", "SAT", "SUN"]

DESIGN = {
    "name": "Monochrome Editorial",
    "tagline": "A presentation deck: gallery-grey pages, giant type, black pills",
    "icon": "🗞️",
    "fonts": ["Unbounded:wght@300;400;500;600;700;800", "Montserrat:wght@400;500;600;700", "JetBrains+Mono:wght@400;600"],
    "variants": VARIANTS,
    "types": TYPE_COLORS,
    "tokens": {
        "--bg": "#e4e4e7", "--surface": "#f1f1f2", "--surface-solid": "#f4f4f5", "--surface-2": "#fafafa", "--field": "#ffffff",
        "--border": "#c4c4c9", "--text": "#121214", "--muted": "#5d5d66", "--sidebar": "#ececee",
        "--radius": "16px", "--radius-sm": "10px", "--btn-radius": "999px", "--field-radius": "999px",
        "--shadow": "0 30px 60px -44px rgba(0,0,0,.55)", "--blur": "0px", "--code-bg": "#0f0f11",
        "--font-body": "'Montserrat', system-ui, sans-serif", "--font-head": "'Unbounded', 'Montserrat', sans-serif",
        "--font-mono": "'JetBrains Mono', ui-monospace, monospace", "--scheme": "light", "--btn": "var(--accent)",
        "--btn-shadow": "none", "--maxw": "1320px", "--drop-radius": "14px", "--tile-radius": "12px", "--logo-radius": "12px",
        "--deep": "color-mix(in srgb, var(--accent) 30%, #09090a)",
    },
    "css": r"""
/* ---------- type + chrome ---------- */
.stApp h1, .stApp h2, .stApp h3 { letter-spacing: -.01em; }
.tlx-logo { background: var(--deep) !important; color: #fff !important; font-size: .9rem; }
[data-testid="stButtonGroup"] button { border-radius: 999px !important; font-weight: 600 !important; font-size: .76rem !important; }
[data-testid="stButtonGroup"] button[aria-checked="true"], [data-testid="stButtonGroup"] button[aria-pressed="true"] { background: var(--deep) !important; border-color: var(--deep) !important; }
[data-testid="stPopoverButton"] { border-radius: 999px !important; }
[data-testid="stFileUploaderDropzone"] { background: color-mix(in srgb, var(--text) 5%, transparent) !important;
  border: 1.5px dashed color-mix(in srgb, var(--text) 40%, transparent) !important; }
.tlx-sidehead { font-weight: 600; font-size: 1.15rem; }
.tlx-pill { font-family: var(--font-body); font-size: .66rem; padding: 3px 10px; }
.tlx-badge { font-size: .62rem; }
.tlx-quote { border-left: 4px solid var(--text); border-radius: 0 12px 12px 0; background: #fff;
  box-shadow: 0 18px 40px -34px rgba(0,0,0,.6); }
.tlx-quote mark, .tlx-reader mark { background: #cfcfd3; }
.tlx-reader { background: #fff; max-height: 460px; }
.tlx-banner { border-radius: 999px; font-size: .84rem; padding: .5rem 1rem; }
.tlx-flag { display: inline-block; margin: .35rem .3rem 0 0; padding: 2px 10px; border-radius: 999px; font: 600 .66rem/1.5 var(--font-mono);
  background: transparent; border: 1px solid color-mix(in srgb, #b77400 55%, transparent); color: #8a5a00; }
.tlx-flag--conflict { border-color: color-mix(in srgb, #b8324a 55%, transparent); color: #8f1f33; }
.tlx-money { color: var(--text); text-decoration: underline; text-underline-offset: 3px; }

/* ---------- masthead: CLAIMS TIMELINE ———— CASE FILES ---------- */
.ed-mast { display: flex; align-items: center; gap: 14px; font: 600 .6rem/1 var(--font-body); letter-spacing: .18em; text-transform: uppercase; color: var(--text); }
.ed-mast i { flex: 1; height: 1px; background: currentColor; opacity: .55; }

/* ---------- hero ---------- */
.ed-hero { position: relative; overflow: hidden; border-radius: 18px; padding: 1.3rem 2rem 1.5rem; margin-bottom: 1rem;
  background: linear-gradient(180deg, #f7f7f8 0%, #e9e9ec 100%); border: 1px solid var(--border); box-shadow: var(--shadow); animation: tlx-rise .5s ease both; }
.ed-hero h1 { position: relative; z-index: 2; font: 500 clamp(2rem, 4.6vw, 3.9rem)/1.02 var(--font-head) !important; text-transform: uppercase;
  margin: 1.6rem 0 .5rem !important; padding: 0 !important; max-width: 82%; letter-spacing: -.02em; }
.ed-hero .sub { position: relative; z-index: 2; color: var(--muted); font-size: .9rem; margin: 0 0 1.1rem; }
.ed-hero .wm { position: absolute; right: -1.5rem; bottom: -1.9rem; z-index: 0; font: 800 clamp(5rem, 13vw, 11rem)/1 var(--font-head);
  color: rgba(0,0,0,.055); letter-spacing: -.03em; text-transform: uppercase; pointer-events: none; white-space: nowrap; }
.ed-orb { position: absolute; z-index: 1; border-radius: 50%; pointer-events: none;
  background: radial-gradient(circle at 32% 28%, #9a9aa0 0%, #3a3a3e 18%, #0b0b0c 55%, #000 100%);
  box-shadow: 0 18px 30px -12px rgba(0,0,0,.55), inset -6px -8px 18px rgba(255,255,255,.06); }
.ed-pills { position: relative; z-index: 2; display: flex; flex-wrap: wrap; gap: .5rem; }
.ed-pill { display: inline-flex; align-items: center; gap: .6rem; padding: 5px 5px 5px 15px; border-radius: 999px; background: var(--deep);
  color: #fff !important; text-decoration: none !important; font: 600 .74rem/1 var(--font-body); transition: transform .15s ease; }
.ed-pill:hover { transform: translateY(-1px); }
.ed-pill b { display: grid; place-items: center; width: 22px; height: 22px; border-radius: 50%; background: #fff; color: var(--deep); font-size: .8rem; }

/* ---------- section heads: KICKER / Title ———— ---------- */
.ed-sec { margin: 1.6rem 0 .9rem; }
.ed-sec small { display: block; font: 600 .6rem/1 var(--font-body); letter-spacing: .18em; text-transform: uppercase; color: var(--muted); margin-bottom: .55rem; }
.ed-sec h2 { display: flex; align-items: center; gap: 1rem; margin: 0 !important; padding: 0 !important; font: 400 clamp(1.4rem, 2.4vw, 2rem)/1.1 var(--font-head) !important; }
.ed-sec h2::after { content: ""; flex: 1; height: 2px; background: var(--text); }

/* ---------- home: case-file index ---------- */
[class*="st-key-ed-row-"] { border-top: 1px solid var(--text); padding: .7rem 0 .55rem; gap: 0 !important; }
.ed-num { font: 300 2.1rem/1 var(--font-head); letter-spacing: -.03em; }
.ed-rowtitle { font: 600 .82rem/1.3 var(--font-body); text-transform: uppercase; letter-spacing: .02em; }
.ed-rowmeta { font-size: .74rem; color: var(--muted); margin-top: .2rem; }
.ed-impact { display: grid; grid-template-columns: repeat(4, 1fr); border: 1px solid var(--border); border-radius: 16px; background: var(--surface-2); overflow: hidden; }
.ed-impact > div { padding: 1.1rem 1.2rem 1.2rem; border-left: 1px solid var(--border); }
.ed-impact > div:first-child { border-left: 0; }
.ed-impact b { display: block; font: 400 2.5rem/1 var(--font-head); letter-spacing: -.03em; }
.ed-impact span { display: block; font-weight: 700; font-size: .82rem; margin-top: .5rem; }
.ed-impact small { color: var(--muted); font-size: .74rem; }
.ed-todo { display: flex; align-items: center; justify-content: space-between; gap: 1rem; padding: .7rem 0; border-top: 1px solid var(--border); font-size: .88rem; }
.ed-todo b { font: 400 1.4rem/1 var(--font-head); margin-right: .7rem; }

/* ---------- case top bar + slides ---------- */
.ed-topbar { display: flex; align-items: center; gap: .8rem; }
.ed-topbar .lbl { font: 600 .8rem var(--font-body); }
[class*="st-key-ed-tabs"] [data-testid="stButtonGroup"] button { border-radius: 6px !important; font-family: var(--font-body) !important;
  text-transform: none; font-weight: 500 !important; }
.ed-foot { text-align: center; font: 600 .62rem/1 var(--font-mono); letter-spacing: .16em; text-transform: uppercase; color: var(--muted); padding-top: .9rem; }
.ed-sheet { background: var(--surface); border-radius: 18px; padding: 1.4rem 1.6rem 1.6rem; box-shadow: var(--shadow); border: 1px solid var(--border); animation: tlx-rise .4s ease both; }
.ed-sheet .ed-sec { margin-top: .4rem; }

/* ---------- key facts: notched cards + liquid-black panel ---------- */
.ed-facts { display: grid; grid-template-columns: 1fr 1fr .78fr; gap: 14px; }
.ed-fact { position: relative; min-height: 172px; padding: 1rem 1.15rem 1.15rem; border: 1px solid var(--border); border-radius: 14px; background: var(--surface-2); }
.ed-fact .n { font: 400 .95rem/1 var(--font-head); }
.ed-fact hr { border: 0; border-top: 1px solid currentColor; opacity: .35; margin: .65rem 0 .9rem; }
.ed-fact .big { font: 500 1.45rem/1.15 var(--font-head); letter-spacing: -.01em; overflow-wrap: anywhere; }
.ed-fact p { font-size: .78rem; line-height: 1.45; color: var(--muted); margin: .5rem 0 0; }
.ed-fact.dark { background: var(--deep); color: #fff; border-color: transparent; border-radius: 14px 0 14px 14px;
  clip-path: polygon(0 0, calc(100% - 28px) 0, 100% 28px, 100% 100%, 0 100%); }
.ed-fact.dark p { color: rgba(255,255,255,.72); }
.ed-liquid { grid-column: 3; grid-row: 1 / span 2; position: relative; overflow: hidden; border-radius: 18px; padding: 1.1rem 1.2rem; color: #fff;
  background: radial-gradient(ellipse 60% 40% at 28% 18%, rgba(255,255,255,.34), transparent 60%),
              radial-gradient(circle at 78% 70%, rgba(255,255,255,.14) 0, transparent 30%),
              radial-gradient(ellipse 80% 50% at 50% 110%, color-mix(in srgb, var(--accent) 45%, #333) 0, transparent 70%),
              linear-gradient(165deg, #2a2a2d 0%, #0a0a0b 55%, #000 100%); }
.ed-liquid::after { content: ""; position: absolute; width: 120px; height: 120px; right: -44px; bottom: -30px; border-radius: 50%;
  background: radial-gradient(circle at 32% 28%, #8d8d93 0%, #2c2c30 22%, #050506 62%); box-shadow: 0 20px 40px -10px #000; }
.ed-liquid h4 { font: 600 .6rem/1 var(--font-body) !important; letter-spacing: .18em; text-transform: uppercase; margin: 0 0 .9rem !important; padding: 0 !important; color: #fff !important; opacity: .75; }
.ed-liquid .row { position: relative; z-index: 1; display: flex; justify-content: space-between; gap: .6rem; font-size: .8rem; padding: .34rem 0;
  border-bottom: 1px solid rgba(255,255,255,.12); max-width: 82%; }
.ed-liquid .row b { font: 500 .85rem var(--font-head); }
.ed-strip { display: grid; grid-template-columns: repeat(3, 1fr); margin-top: 14px; border: 1px solid var(--border); border-radius: 14px; background: var(--surface-2); overflow: hidden; }
.ed-strip > div { padding: 1rem 1.2rem 1.1rem; border-left: 1px solid var(--border); }
.ed-strip > div:first-child { border-left: 0; }
.ed-strip b { display: block; font: 400 2.6rem/1 var(--font-head); letter-spacing: -.03em; }
.ed-strip span { display: block; font-weight: 700; font-size: .84rem; margin-top: .55rem; }
.ed-strip small { color: var(--muted); font-size: .74rem; }
@media (max-width: 1100px) { .ed-facts { grid-template-columns: 1fr 1fr; } .ed-liquid { display: none; } .ed-impact { grid-template-columns: 1fr 1fr; } }

/* ---------- timeline: table of contents with huge day numbers ---------- */
.ed-day { display: grid; grid-template-columns: 150px 1fr; gap: 1.6rem; border-top: 2px solid var(--text); padding: 1rem 0 1.1rem; animation: tlx-rise .45s ease both; }
.ed-day .d b { display: block; font: 300 4.4rem/.9 var(--font-head); letter-spacing: -.05em; }
.ed-day .d span { display: block; margin-top: .45rem; font: 600 .62rem/1.5 var(--font-body); letter-spacing: .18em; text-transform: uppercase; }
.ed-day .d small { color: var(--muted); font: 600 .6rem var(--font-mono); letter-spacing: .14em; }
.ed-day .d.undated b { font-size: 2.2rem; }
.ed-ev { padding: .1rem 0 .9rem; margin-bottom: .8rem; border-bottom: 1px dashed var(--border); }
.ed-ev:last-child { border-bottom: 0; margin-bottom: 0; padding-bottom: 0; }
.ed-ev .top { display: flex; flex-wrap: wrap; align-items: center; gap: .4rem; }
.ed-ev .src { margin-left: auto; font: .66rem var(--font-mono); color: var(--muted); }
.ed-ev p { font-size: 1rem; line-height: 1.45; margin: .5rem 0 .1rem; }
.ed-ev .go { font: 600 .7rem var(--font-body); color: var(--text) !important; text-decoration: underline; text-underline-offset: 3px; }
.ed-ev .tlx-evidence summary { color: var(--text); }

/* ---------- evidence spotlight ---------- */
.ed-spot h3 { font: 500 1.35rem/1.3 var(--font-head) !important; margin: .3rem 0 .7rem !important; padding: 0 !important; }
.ed-spot .badges { display: flex; flex-wrap: wrap; gap: .4rem; margin-bottom: .4rem; }
.ed-meta { font: .7rem var(--font-mono); color: var(--muted); margin-top: .7rem; }
.ed-srchead { font: 600 .8rem var(--font-body); margin: .2rem 0 .5rem; }

/* ---------- data: a dark screen ---------- */
.ed-screen { --text: #e9e9ec; --muted: #8a8a93; --accent: #ffffff; --popdeep: #c7c7cf; background: #0e0e10; border-radius: 18px;
  padding: 1rem 1.2rem; max-height: 560px; overflow: auto; box-shadow: var(--shadow); }
.ed-screen .bar { display: flex; justify-content: space-between; font: .66rem var(--font-mono); color: #8a8a93; letter-spacing: .08em;
  border-bottom: 1px solid #2a2a2e; padding-bottom: .6rem; margin-bottom: .7rem; }
""",
}


# ---------------------------------------------------------------------------
# Small HTML pieces
# ---------------------------------------------------------------------------
ORBS_HOME = [(88, 30, 34), (80, 48, 52), (70, 76, 22)]  # (left %, top %, size px)
ORBS_CASE = [(90, 30, 30), (79, 56, 58)]


def masthead(right: str) -> str:
    return f'<div class="ed-mast"><span>Claims timeline</span><i></i><span>{esc(right)}</span></div>'


def pill(label: str, href: str) -> str:
    return f'<a class="ed-pill" href="{href}" target="_self">{esc(label)} <b>→</b></a>'


def hero(title: str, sub: str, watermark: str, pills: list[tuple[str, str]], right: str, orbs) -> str:
    orb_html = "".join(f'<span class="ed-orb" style="left:{x}%;top:{y}%;width:{s}px;height:{s}px"></span>' for x, y, s in orbs)
    return (f'<div class="ed-hero">{masthead(right)}<div class="wm">{esc(watermark)}</div>{orb_html}'
            f"<h1>{esc(title)}</h1><p class='sub'>{esc(sub)}</p>"
            f'<div class="ed-pills">{"".join(pill(label, href) for label, href in pills)}</div></div>')


def section(kicker: str, title: str, anchor: str = "") -> str:
    a = f' id="{anchor}"' if anchor else ""
    return f'<div class="ed-sec"{a}><small>{esc(kicker)}</small><h2>{esc(title)}</h2></div>'


def keep_mode() -> None:
    """Links reload the page, so the Scroll / Slides choice travels in the URL."""
    if "ed-mode" not in st.session_state:
        m = st.query_params.get("mode", "Slides")
        st.session_state["ed-mode"] = m if m in MODES else "Slides"
    st.session_state["keep_params"] = {"mode": st.session_state["ed-mode"]}


def _mode_changed() -> None:
    st.query_params["mode"] = st.session_state["ed-mode"]


def top_bar(left_html: str, back: bool) -> None:
    c1, c2, c3, c4 = st.columns([5, 1.6, 1, 1], vertical_alignment="center")
    with c1:
        if back:
            a, b = st.columns([0.11, 1], vertical_alignment="center")
            a.html(core.logo_html(40))
            b.button("Case files", icon=":material/arrow_back:", type="tertiary", on_click=core.go, args=("home",), key="ed-back")
        else:
            st.html(f'<div class="ed-topbar">{core.logo_html(40)}{left_html}</div>')
    if back:
        c2.segmented_control("Mode", MODES, key="ed-mode", required=True, label_visibility="collapsed",
                             format_func=lambda m: {"Scroll": "☰ Scroll", "Slides": "▭ Slides"}[m], on_change=_mode_changed)
    with c3:
        core.settings_menu(DESIGN)
    with c4:
        core.help_popover("Help")


# ---------------------------------------------------------------------------
# Home
# ---------------------------------------------------------------------------
def render_home() -> None:
    top_bar('<span class="lbl">Case files</span>', back=False)
    cases_all = core.list_cases("Newest first")
    if cases_all is None:
        return
    summ = core.case_summaries(tuple(c["case_id"] for c in cases_all))
    newest = cases_all[0]["case_id"] if cases_all else None
    st.html(hero("Every claim, on the record",
                  "Evidence-grounded timelines — every date traced to the line it came from.",
                  "Archive",
                  [("Timelines", "#ed-cases"),
                   ("Evidence", core.case_href(newest, page="Evidence") if newest else "#ed-cases"),
                   ("Review", "#ed-review")],
                  "Case files — MSU AI Club × Auto-Owners", ORBS_HOME))

    with st.container(key="ed-toolbar"):
        c1, c2, c3 = st.columns([3, 1.2, 1.2], vertical_alignment="center")
        query = c1.text_input("Search", placeholder="Search case files…", key="ed-q", icon=":material/search:",
                              label_visibility="collapsed")
        sort = c2.selectbox("Sort", ["Newest first", "Oldest first", "A → Z"], key="ed-sort", label_visibility="collapsed")
        if c3.button("New timeline", type="primary", icon=":material/add:", width="stretch", key="ed-new"):
            core.new_timeline_dialog()
    cases = core.list_cases(sort, query) or []

    st.html(section(f"{len(cases)} of {len(cases_all)} on file", "The case files", "ed-cases"))
    if not cases:
        st.html(core.empty_state("🗂", "No case files", "Click New timeline and drop a claim's documents."
                                 if not cases_all else "Nothing matches the search."))
    for k, c in enumerate(cases, start=1):
        cid = c["case_id"]
        with st.container(key=f"ed-row-{cid}"):
            n, body, open_, menu = st.columns([0.55, 6, 1, 0.5], vertical_alignment="center")
            n.html(f'<div class="ed-num">{k:02d}</div>')
            body.html(f'<div class="ed-rowtitle">{esc(c["title"])}</div><div class="ed-rowmeta">'
                      f'{esc(core.events_label(c))} · {c["sources"]} document{"s" if c["sources"] != 1 else ""} · '
                      f'created {esc(core.format_date(str(c.get("created_at") or "")))}</div>')
            open_.button("Open", key=f"ed-open-{cid}", type="primary", width="stretch", icon=":material/arrow_forward:",
                         on_click=core.go, args=("case", cid))
            with menu:
                core.case_menu(c)

    docs = sum(c["sources"] or 0 for c in cases_all)
    total = sum(c["events"] or 0 for c in cases_all)
    review = sum(s.get("review", 0) for s in summ.values())
    confs = [s["conf"] for s in summ.values() if s.get("conf") is not None]
    st.html(section("Impact in numbers", "Across every case file", "ed-impact")
            + '<div class="ed-impact">'
            f'<div><b>{len(cases_all)}</b><span>Case files</span><small>{sum(1 for c in cases_all if c["events"] is not None)} with a timeline</small></div>'
            f'<div><b>{docs}</b><span>Documents</span><small>read for the timelines</small></div>'
            f'<div><b>{total}</b><span>Events</span><small>each tied to its source text</small></div>'
            f'<div><b>{core.pct(sum(confs) / len(confs)) if confs else "—"}</b><span>Confidence</span><small>average per case</small></div></div>')

    todo = sorted(((c, summ[c["case_id"]]["review"]) for c in cases_all if summ.get(c["case_id"], {}).get("review")),
                  key=lambda x: -x[1])
    st.html(section("Things to review", "Needs a second look", "ed-review")
            + ("".join(f'<div class="ed-todo"><span><b>{n}</b>{esc(c["title"])}</span>'
                       f'{pill("Review", core.case_href(c["case_id"], page="Timeline", review="1"))}</div>' for c, n in todo)
               or '<p style="color:var(--muted)">Nothing waiting — no inferred dates, low confidence, flags or conflicts.</p>'))
    st.html('<div style="height:1.2rem"></div>')
    core.render_real_case_panel()


# ---------------------------------------------------------------------------
# Case
# ---------------------------------------------------------------------------
def key_facts(view: dict, events: list[dict], stats: dict) -> str:
    dated = [e for e in events if e.get("event_date")]
    loss = next((e for e in dated if e.get("event_type") == "loss"), None)
    first = loss or (dated[0] if dated else None)
    if first:
        lead = "The loss" if loss else "First event"
        c1 = (core.format_date(first["event_date"]), f"<b>{lead}</b> — {esc(first.get('summary', ''))}")
    else:
        c1 = ("—", "No dated events yet.")
    read = sum(1 for s in view["sources"] if s["text"].strip())
    unread = len(view["failed"]) + sum(1 for s in view["sources"] if not s["text"].strip())
    c2 = (f"{read} read", "<b>Documents</b> — " + (f"{unread} could not be read." if unread else "every one was read."))
    paid = stats["paid"]
    c3 = (f"${paid:,.2f}" if paid is not None else "—",
          "<b>Money</b> — total of payment events (amounts as written)." if paid is not None else "<b>Money</b> — no payment amounts found.")
    c4 = (str(stats["review"]), "<b>To review</b> — inferred dates, low confidence, flags or conflicts.")

    def card(n: int, big: str, text: str, dark: bool) -> str:
        return (f'<div class="ed-fact{" dark" if dark else ""}"><span class="n">{n:02d}</span><hr>'
                f'<div class="big">{esc(big)}</div><p>{text}</p></div>')

    rows = "".join(f'<div class="row"><span>{core.TYPE_LABELS[t]}</span><b>{n}</b></div>' for t, n in stats["by_type"].items() if n)
    liquid = f'<div class="ed-liquid"><h4>By type</h4>{rows or "<div class=row>No events</div>"}</div>'
    strip = ('<div class="ed-strip">'
             f'<div><b>{stats["count"]}</b><span>Events</span><small>found in the documents</small></div>'
             f'<div><b>{stats["days"]}</b><span>Days covered</span><small>{esc(core.date_range_text(stats))}</small></div>'
             f'<div><b>{core.pct(stats["avg_conf"])}</b><span>Confidence</span><small>average across events</small></div></div>')
    return ('<div class="ed-facts">' + card(1, *c1, False) + card(2, *c2, True) + liquid
            + card(3, *c3, True) + card(4, *c4, False) + "</div>" + strip)


def event_row(e: dict, sources_by_id: dict, case_id: str, spot_href) -> str:
    return (f'<div class="ed-ev"><div class="top">{core.type_pill(e.get("event_type"))}{core.basis_badge(e)}{core.conf_badge(e)}'
            f'<span class="src">{esc(core.source_name(e, sources_by_id))}</span></div>'
            f'<p>{core.highlight_money(e.get("summary", ""))}</p>{core.warnings_html(e)}'
            f'{core.evidence_details_html(e, sources_by_id)}'
            + (f'<a class="go" href="{spot_href(e)}" target="_self">Spotlight this event →</a>' if spot_href and e.get("event_id") else "")
            + "</div>")


def day_groups(events: list[dict], sources_by_id: dict, case_id: str, spot_href) -> str:
    groups: dict = {}
    for e in events:
        groups.setdefault(e.get("event_date"), []).append(e)
    out = []
    for iso, evs in groups.items():
        d = core.parse_date(iso)
        if d:
            head = (f'<div class="d"><b>{d.day:02d}</b><span>{core.MONTHS[d.month - 1]} {d.year}</span>'
                    f'<small>{WEEKDAYS[d.weekday()]} · {len(evs)} event{"s" if len(evs) != 1 else ""}</small></div>')
        else:
            head = '<div class="d undated"><b>No date</b><span>never guessed</span><small>kept last</small></div>'
        out.append(f'<div class="ed-day">{head}<div>{"".join(event_row(e, sources_by_id, case_id, spot_href) for e in evs)}</div></div>')
    return "".join(out)


def timeline_section(view: dict, events: list[dict], sources_by_id: dict, spot_href) -> None:
    c1, c2 = st.columns([4, 1.1])
    with c1:
        visible = core.filter_events(events, sources_by_id, view["id"])
    with c2:
        core.export_menu(view, visible, sources_by_id)
    st.html(day_groups(visible, sources_by_id, view["id"], spot_href) if visible else core.no_events_message(view, visible))


def evidence_section(view: dict, events: list[dict], sources_by_id: dict) -> None:
    cid = view["id"]
    key = f"ed-ev-{cid}"
    if st.session_state.get(key) not in range(len(events)):
        st.session_state.pop(key, None)
    pick = st.selectbox("Event", range(len(events)), key=key,
                        format_func=lambda i: f"{core.short_date(events[i].get('event_date'))} — {events[i].get('summary', '')[:110]}")
    e = events[pick or 0]
    left, right = st.columns([1.15, 1], gap="large")
    left.html(f'<div class="ed-spot"><h3>{core.highlight_money(e.get("summary", ""))}</h3>'
              f'<div class="badges">{core.type_pill(e.get("event_type"))}{core.basis_badge(e)}{core.conf_badge(e)}</div>'
              f'{core.warnings_html(e)}{core.evidence_items_html(e, sources_by_id)}'
              f'<div class="ed-meta">event date {esc(e.get("event_date") or "none")} · document date {esc(e.get("artifact_date") or "unknown")}'
              + (f' · date text “{esc(e["date_text"])}”' if e.get("date_text") else "") + "</div></div>")
    cited = [a for a in dict.fromkeys([e.get("source")] + [i.get("artifact_id") for i in e.get("evidence", [])]) if a in sources_by_id]
    with right:
        if not cited:
            st.caption("The source document for this event is not in the case any more.")
            return
        sid = cited[0]
        if len(cited) > 1:
            sid = st.selectbox("Source", cited, format_func=lambda a: sources_by_id[a]["name"], key=f"ed-evsrc-{cid}-{pick}")
        st.html(f'<div class="ed-srchead">Full source — {esc(sources_by_id[sid]["name"])}</div>'
                + core.source_reader_html(sources_by_id[sid], [e]))


def data_section(view: dict, events: list[dict], sources_by_id: dict) -> None:
    cid = view["id"]
    c1, c2, c3 = st.columns([1.3, 1.6, 1], vertical_alignment="center")
    fmt = c1.segmented_control("Format", ["JSON", "JSONL"], default="JSON", key=f"ed-raw-{cid}", label_visibility="collapsed") or "JSON"
    pretty = c2.toggle("One field per line", key=f"ed-rawpretty-{cid}", disabled=fmt == "JSON")
    with c3:
        core.export_menu(view, events, sources_by_id, "Download", key="-data")
    report = (view["run"] or {}).get("run_report") or {}
    tl = (view["run"] or {}).get("timeline") or {}
    facts = [f"{len(events)} events", f"model {tl.get('model', '—')}"]
    if tl.get("prompt_version"):
        facts.append(f"prompt {tl['prompt_version']}")
    if report.get("cost_usd") is not None:
        facts.append(f"${report['cost_usd']:.4f}")
    if report.get("text_source"):
        facts.append(f"text from {report['text_source']}")
    st.html(f'<div class="ed-screen"><div class="bar"><span>{esc(cid)}.{fmt.lower()}</span><span>{esc(" · ".join(facts))}</span></div>'
            f"{core.pretty_json_html(events, fmt, pretty)}</div>")


KEYS_JS = """<script>
(function () {
  if (window.__edKeys) return; window.__edKeys = true;
  document.addEventListener('keydown', function (e) {
    if (e.altKey || e.ctrlKey || e.metaKey) return;
    var t = e.target;
    if (t && t.closest && t.closest('input, textarea, select, [contenteditable="true"], [role="listbox"], [role="dialog"]')) return;
    var k = e.key === 'ArrowRight' ? 'next' : (e.key === 'ArrowLeft' ? 'prev' : null);
    if (!k) return;
    var b = document.querySelector('.st-key-ed-' + k + ' button');
    if (b && !b.disabled) { e.preventDefault(); b.click(); }
  });
})();
</script>"""


def _step(key: str, delta: int) -> None:
    i = SLIDES.index(st.session_state.get(key, SLIDES[0]))
    st.session_state[key] = SLIDES[max(0, min(len(SLIDES) - 1, i + delta))]


def render_case(case_id: str) -> None:
    view = core.load_view(case_id)
    if view is None:
        return
    sources_by_id = {s["artifact_id"]: s for s in view["sources"]}
    core.render_sources_sidebar(view)
    events = core.included_events(view)
    stats = core.case_stats(events, sources_by_id)
    slide_key = f"ed-slide-{case_id}"

    # links from other pages: ?open=<case>&page=Timeline&review=1&ev=<event id>
    extra = st.session_state.pop("nav_extra", {})
    if extra.get("page") in SLIDES:
        st.session_state[slide_key] = extra["page"]
    if st.query_params.get("review"):
        st.session_state[f"rev-{case_id}"] = True
        del st.query_params["review"]
    if st.query_params.get("ev"):
        idx = next((i for i, e in enumerate(events) if e.get("event_id") == st.query_params["ev"]), None)
        if idx is not None:
            st.session_state[f"ed-ev-{case_id}"] = idx
        del st.query_params["ev"]
    st.session_state.setdefault(slide_key, SLIDES[0])

    top_bar("", back=True)
    slides = st.session_state["ed-mode"] == "Slides"

    def link(page: str, anchor: str) -> str:
        return core.case_href(case_id, page=page) if slides else f"#{anchor}"

    def spot_href(e: dict) -> str:
        return core.case_href(case_id, page="Evidence", ev=e["event_id"])

    cover = hero(view["title"],
                 f"{stats['count']} events · {core.date_range_text(stats)} · {len(view['sources'])} documents",
                 "Claim",
                 [("Timeline", link("Timeline", "ed-timeline")), ("Evidence", link("Evidence", "ed-evidence")),
                  ("Review", core.case_href(case_id, page="Timeline", review="1"))],
                 "This claim at a glance", ORBS_CASE)

    def run_controls() -> None:
        core.render_run_panel(view)
        core.status_banners(view)

    if not slides:
        st.html(cover)
        run_controls()
        st.html('<div class="ed-sheet">' + section("Key facts", "This claim at a glance") + key_facts(view, events, stats) + "</div>")
        st.html(section("Timeline", "Day by day", "ed-timeline"))
        if events:
            timeline_section(view, events, sources_by_id, spot_href)
            st.html(section("Evidence", "Evidence spotlight", "ed-evidence"))
            evidence_section(view, events, sources_by_id)
            st.html(section("Data", "The raw timeline", "ed-data"))
            data_section(view, events, sources_by_id)
        else:
            st.html(core.no_events_message(view, events))
        return

    with st.container(key="ed-tabs"):
        st.segmented_control("Slide", SLIDES, key=slide_key, required=True, label_visibility="collapsed",
                             format_func=lambda s: f"{SLIDES.index(s) + 1:02d} {s}")
    page = st.session_state[slide_key]
    if page == "Cover":
        st.html(cover)
        run_controls()
    elif page == "Key facts":
        st.html('<div class="ed-sheet">' + section("Key facts", "This claim at a glance") + key_facts(view, events, stats) + "</div>")
    elif not events:
        st.html(core.no_events_message(view, events))
    elif page == "Timeline":
        st.html(section("Timeline", "Day by day"))
        timeline_section(view, events, sources_by_id, spot_href)
    elif page == "Evidence":
        st.html(section("Evidence", "Evidence spotlight"))
        evidence_section(view, events, sources_by_id)
    else:
        st.html(section("Data", "The raw timeline"))
        data_section(view, events, sources_by_id)

    i = SLIDES.index(page)
    prev, mid, nxt = st.columns([1, 2, 1], vertical_alignment="center")
    prev.button("Previous", icon=":material/arrow_back:", key="ed-prev", width="stretch", disabled=i == 0,
                on_click=_step, args=(slide_key, -1))
    mid.html(f'<div class="ed-foot">{i + 1:02d} / {len(SLIDES):02d} — {esc(page)} · ← / → keys</div>')
    nxt.button("Next", icon=":material/arrow_forward:", key="ed-next", width="stretch", disabled=i == len(SLIDES) - 1,
               on_click=_step, args=(slide_key, 1))
    st.html(KEYS_JS, unsafe_allow_javascript=True)


core.page_setup(DESIGN)
keep_mode()
core.route(render_home, render_case)
