"""Design 5 — Paper Timeline: an LLM claim-timeline extractor dressed as stationery.

You add a claim's documents (files, a .zip or a whole folder), the model reads
them and extracts dated events, and every event links back to the exact text it
came from. This design shows that result on paper: a ring-binder nav rail, folder
tabs, tickets, stacked sheets, a spiral calendar with hover previews, index-card
events, a lined "to review" list, and the raw JSON on a little computer screen.

Quality-of-life: back / forward arrows, color stories in the Look menu, comfy or
compact spacing, an editable profile and greeting, an event-type guide, a model
box with live OpenRouter suggestions, and zip / folder upload.

Run (inside the project):  uv run --env-file .env streamlit run frontend/designs/paper_timeline.py --server.port 8605
Run (no project, demo):    uv run --python 3.12 --with streamlit==1.67.0 streamlit run paper_timeline.py
"""

from __future__ import annotations

import calendar
import json
import math
from datetime import date, timedelta
from urllib.parse import quote, urlencode

import streamlit as st

import core
from core import esc

# Color stories: same tone in every theme (only the hues change). Each role keeps the
# same lightness/saturation; the dark color always has ~4.4:1 contrast with white text.
COLOR_STORIES = [
    {"name": "Dusk blue", "deep": "#687997", "text": "#384152", "muted": "#697486", "mid": "#b0bdd4", "soft": "#d3dbe9", "bg": "#f1f3f6", "paper": "#fafbfc", "border": "#ccd1dc", "pop": "#edcfd0", "popdeep": "#ce9799", "note1": "#e0e6f0", "note2": "#f7dedf", "note3": "#f1ece9"},
    {"name": "Lilac", "deep": "#836f9f", "text": "#423752", "muted": "#756986", "mid": "#beaed5", "soft": "#dcd2ea", "bg": "#f3f0f7", "paper": "#fbfafc", "border": "#d2cbdc", "pop": "#edcfdc", "popdeep": "#ce97af", "note1": "#e7e0f0", "note2": "#f7dee9", "note3": "#e5f5f0"},
    {"name": "Peach", "deep": "#ab6746", "text": "#534037", "muted": "#867369", "mid": "#dcb9a8", "soft": "#eed8ce", "bg": "#f8f2f0", "paper": "#fcfbfa", "border": "#ddd0ca", "pop": "#cfedd9", "popdeep": "#97ceaa", "note1": "#f2e4de", "note2": "#e0f5e8", "note3": "#f5eae5"},
    {"name": "Sage", "deep": "#737b61", "text": "#484d3d", "muted": "#7d8669", "mid": "#c6ceb6", "soft": "#e0e5d7", "bg": "#f4f5f2", "paper": "#fbfcfb", "border": "#d5d9ce", "pop": "#edd4cf", "popdeep": "#cea097", "note1": "#eaede3", "note2": "#f7e2de", "note3": "#f3eee7"},
    {"name": "Tide", "deep": "#4d8083", "text": "#375253", "muted": "#698586", "mid": "#a8d9db", "soft": "#ceeced", "bg": "#f0f7f8", "paper": "#fafcfc", "border": "#cadcdd", "pop": "#edd9cf", "popdeep": "#ceaa97", "note1": "#def2f2", "note2": "#f7e7de", "note3": "#f5eae5"},
    {"name": "Blush", "deep": "#a56866", "text": "#533837", "muted": "#866a69", "mid": "#dbaaa8", "soft": "#edcfce", "bg": "#f8f0f0", "paper": "#fcfafa", "border": "#ddcbca", "pop": "#cfe1ed", "popdeep": "#97b9ce", "note1": "#f2dede", "note2": "#deedf7", "note3": "#f5f5e5"},
    {"name": "Ink & ivory", "deep": "#69686c", "text": "#353437", "muted": "#6f6d6a", "mid": "#c9c2b6", "soft": "#e6e1d8", "bg": "#f4f1eb", "paper": "#fbfaf7", "border": "#d8d2c7", "pop": "#e9e1d2", "popdeep": "#c9b99c", "note1": "#efebe4", "note2": "#e6e1d8", "note3": "#f2efe9"},
]
TYPE_COLORS = {"loss": "#a74444", "contact": "#446fa7", "inspection": "#a77244", "estimate": "#7244a7", "repair": "#44a799", "payment": "#44a75d", "decision": "#917b3b", "other": "#677383"}

DESIGN = {
    "name": "Paper Timeline",
    "tagline": "Claim timelines on soft pastel stationery: binder, folders, tickets, sticky notes",
    "icon": "🗓️",
    "fonts": ["Montserrat:wght@500;600;700;800", "Nunito:wght@400;600;700;800", "Caveat:wght@600;700", "JetBrains+Mono:wght@400;600"],
    "variants": [(t["name"], t["deep"], t["mid"]) for t in COLOR_STORIES],
    "types": TYPE_COLORS,
    "tokens": {
        "--bg": "linear-gradient(180deg, #eef3f8 0%, #e4ebf3 100%)",
        "--surface": "#f6f7f9", "--surface-solid": "#f6f7f9", "--surface-2": "#ffffff", "--field": "#ffffff", "--border": "#cfd9e5",
        "--text": "#1f2b3b", "--muted": "#66768a", "--sidebar": "#c9d7e6", "--radius": "22px", "--radius-sm": "10px", "--btn-radius": "10px",
        "--shadow": "0 10px 30px -22px rgba(40,70,110,.45)", "--blur": "0px", "--code-bg": "#26354b",
        "--font-body": "'Nunito', system-ui, sans-serif", "--font-head": "'Montserrat', system-ui, sans-serif",
        "--font-mono": "'JetBrains Mono', ui-monospace, monospace", "--scheme": "light", "--btn": "var(--accent)",
        "--btn-shadow": "3px 3px 0 color-mix(in srgb, var(--accent) 35%, transparent)", "--maxw": "1380px",
        "--hand": "'Caveat', 'Comic Sans MS', cursive", "--paper": "#ffffff", "--ink-line": "#dbe5f0",
    },
    "css": r"""
/* ---------- general paper vibe ---------- */
[data-testid="stButtonGroup"] button { border-radius: 6px !important; border: 1.5px solid var(--accent) !important; box-shadow: 2px 2px 0 var(--accent) !important;
  background: var(--note1) !important; color: var(--accent) !important; font-family: var(--font-head) !important; font-weight: 700 !important;
  font-size: .76rem !important; letter-spacing: .06em; text-transform: uppercase; }
[data-testid="stButtonGroup"] button[aria-checked="true"], [data-testid="stButtonGroup"] button[aria-pressed="true"] { transform: translate(2px, 2px); box-shadow: none !important; }
.pl-hand { font-family: var(--hand); }

/* ---------- binder rail ---------- */
.st-key-pl-rail { position: relative; background: var(--soft); border-radius: 26px 8px 8px 26px;
  padding: 0 1.4rem 1.2rem .8rem !important; min-height: 80vh; gap: .45rem !important; box-shadow: 6px 6px 0 color-mix(in srgb, var(--accent) 18%, transparent); }
.st-key-pl-rail::after { content: ""; position: absolute; top: 24px; bottom: 24px; right: 7px; width: 14px; pointer-events: none;
  background: radial-gradient(circle 5px at 50% 50%, var(--bgc) 4px, var(--accent) 4.5px 6px, transparent 6.5px) 0 0 / 14px 46px repeat-y; }
.st-key-pl-rail button { justify-content: flex-start !important; }
.st-key-pl-rail button[data-testid="stBaseButton-tertiary"] { color: var(--text) !important; }
.st-key-pl-rail button[data-testid="stBaseButton-secondary"] { background: var(--paper) !important; border: 0 !important; border-radius: 12px 0 0 12px !important;
  margin-right: -1.6rem !important; width: calc(100% + 1.6rem) !important; box-shadow: -3px 4px 0 color-mix(in srgb, var(--accent) 25%, transparent) !important; }
.pl-ribbon { width: 74%; margin: 0 0 1.2rem .2rem; padding: 1.1rem .7rem 1.4rem; background: var(--accent); color: #fff; font-family: var(--font-head); font-weight: 800;
  font-size: .78rem; letter-spacing: .12em; line-height: 1.35; clip-path: polygon(0 0, 100% 0, 100% 100%, 50% 82%, 0 100%); text-align: center; }
.pl-ribbon span { display: block; font-size: 1.6rem; letter-spacing: 0; }
.pl-railart { height: 110px; margin: .4rem 0; background: var(--dd-plane) center / contain no-repeat; opacity: .9; }

/* ---------- header ---------- */
.pl-hello { position: relative; }
.pl-hello h1 { font-family: var(--font-head); font-weight: 800; font-size: 1.9rem; letter-spacing: .02em; text-transform: uppercase; margin: 0; color: var(--text); display: inline-block; }
.pl-hello h1::after { content: ""; display: block; height: 14px; margin-top: 2px; background: var(--dd-squig) left center / 220px 14px repeat-x; }
.pl-bubble { display: inline-block; position: relative; margin-top: .55rem; background: var(--paper); border: 1.5px solid var(--accent); border-radius: 14px; padding: .3rem .9rem;
  font-family: var(--hand); font-size: 1.25rem; color: var(--accent); box-shadow: 3px 3px 0 color-mix(in srgb, var(--accent) 25%, transparent); }
.pl-bubble::before { content: ""; position: absolute; left: 22px; top: -8px; width: 12px; height: 12px; background: var(--paper); border-left: 1.5px solid var(--accent); border-top: 1.5px solid var(--accent); transform: rotate(45deg); }
.pl-user { display: flex; align-items: center; gap: 10px; justify-content: flex-end; font-size: .85rem; }
.pl-user i { width: 44px; height: 44px; border-radius: 40% 60% 55% 45% / 50% 45% 55% 50%; background: linear-gradient(135deg, var(--accent-2), var(--accent)); display: grid; place-items: center;
  font-style: normal; color: #fff; font-weight: 800; box-shadow: 3px 3px 0 color-mix(in srgb, var(--accent) 30%, transparent); }
.pl-user small { display: block; color: var(--muted); }

/* ---------- illustration band ---------- */
.pl-band { position: relative; height: 190px; border-radius: 30px 30px 30px 6px; overflow: hidden; margin: .4rem 0 1rem;
  background: radial-gradient(circle at 92% 120%, var(--paper) 0 70px, transparent 71px), var(--note1); border: 1.5px solid color-mix(in srgb, var(--accent) 30%, transparent); }
.pl-band::before { content: ""; position: absolute; inset: 0; background: var(--dd-orbit) center / cover no-repeat; opacity: .9; }
.pl-band .t { position: absolute; left: 1.6rem; top: 1.3rem; z-index: 1; max-width: 40%; }
.pl-band .t b { font-family: var(--font-head); font-weight: 800; font-size: 1.5rem; text-transform: uppercase; color: var(--text); display: block; line-height: 1.15; }
.pl-band .t span { font-family: var(--hand); font-size: 1.35rem; color: var(--accent); }
.pl-art { position: absolute; background-repeat: no-repeat; background-size: contain; background-position: center; pointer-events: none; }
.pl-art.code { width: 210px; height: 150px; right: 14%; top: 18px; background-image: var(--dd-code); transform: rotate(-6deg); }
.pl-art.mag { width: 120px; height: 130px; right: 2%; top: 40px; background-image: var(--dd-mag); transform: rotate(8deg); }
.pl-art.folder { width: 150px; height: 112px; right: 34%; top: 64px; background-image: var(--dd-folder); transform: rotate(4deg); }
.pl-art.spark { width: 28px; height: 28px; background-image: var(--dd-spark); }

/* ---------- generic card ---------- */
.pl-card { position: relative; background: var(--surface); border: 1px solid var(--border); border-radius: 22px; padding: 1.1rem 1.2rem; box-shadow: var(--shadow); }
.pl-card h3 { font-family: var(--font-head); text-transform: uppercase; font-size: 1.05rem; letter-spacing: .03em; margin: 0 0 .2rem; color: var(--text); font-weight: 800; }
.pl-card .sub { font-size: .8rem; color: var(--muted); margin-bottom: .8rem; }
.pl-corner { position: absolute; right: 14px; top: -22px; width: 92px; height: 70px; background-repeat: no-repeat; background-size: contain; transform: rotate(6deg); pointer-events: none; }
.pl-tag { display: inline-block; font-family: var(--font-head); font-size: .72rem; font-weight: 800; letter-spacing: .08em; text-transform: uppercase; padding: 4px 14px; border-radius: 4px;
  background: var(--soft); border: 1.5px solid var(--accent); color: var(--accent); box-shadow: 2px 2px 0 var(--accent); }

/* ---------- paper shapes ---------- */
.sh-folder { border-radius: 0 22px 22px 22px !important; margin-top: 22px; }
.sh-folder::before { content: attr(data-tab); position: absolute; left: -1px; top: -22px; height: 23px; padding: 4px 26px 0 16px; background: inherit;
  border-radius: 12px 0 0 0; clip-path: polygon(0 0, calc(100% - 16px) 0, 100% 100%, 0 100%); font-family: var(--font-head); font-size: .66rem; font-weight: 800; letter-spacing: .12em; color: inherit; }
.sh-stack { box-shadow: 7px 7px 0 -1px var(--paper), 7px 7px 0 0 color-mix(in srgb, var(--accent) 45%, transparent), 14px 14px 0 -1px var(--bgc), 14px 14px 0 0 color-mix(in srgb, var(--accent) 30%, transparent) !important; margin-right: 14px; }
.sh-ticket { border-radius: 14px !important;
  -webkit-mask: radial-gradient(circle 13px at 0 50%, #0000 98%, #000) left / 51% 100% no-repeat, radial-gradient(circle 13px at 100% 50%, #0000 98%, #000) right / 51% 100% no-repeat;
          mask: radial-gradient(circle 13px at 0 50%, #0000 98%, #000) left / 51% 100% no-repeat, radial-gradient(circle 13px at 100% 50%, #0000 98%, #000) right / 51% 100% no-repeat; }
.sh-capsule { border-radius: 999px !important; }
.sh-tilt-l { transform: rotate(-1.2deg); } .sh-tilt-r { transform: rotate(1deg); }

/* ---------- home: case cards ---------- */
.pl-course { position: relative; border-radius: 22px; padding: 1.1rem 1.3rem; display: block; text-decoration: none !important; margin: 0 0 22px; transition: transform .2s;
  background: var(--soft); color: var(--text) !important; }
.pl-course.dark { background: var(--accent); color: #fff !important; }
.pl-course.sh-folder { margin-top: 34px; }
.pl-course:hover { transform: translate(3px, -2px) rotate(-.4deg); }
.pl-course .top { display: flex; justify-content: space-between; align-items: flex-start; gap: 10px; }
.pl-course b { font-family: var(--font-head); text-transform: uppercase; font-size: 1rem; letter-spacing: .02em; line-height: 1.25; }
.pl-course small { font-size: .8rem; opacity: .85; }
.pl-course .bar { height: 7px; border-radius: 7px; background: rgba(255,255,255,.55); margin-top: .7rem; overflow: hidden; }
.pl-course .bar i { display: block; height: 100%; background: repeating-linear-gradient(90deg, currentColor 0 10px, transparent 10px 13px); }
.pl-course .go { font-size: .78rem; margin-top: .5rem; text-align: right; opacity: .85; }
.pl-course.sh-ticket { display: grid; grid-template-columns: 1fr 88px; padding: 0; }
.pl-course.sh-ticket .main { padding: 1.1rem 1.3rem 1.1rem 1.6rem; }
.pl-course.sh-ticket .stub { border-left: 2px dashed currentColor; display: grid; place-items: center; text-align: center; font-family: var(--font-head); font-weight: 800; padding: .6rem; opacity: .95; }
.pl-course.sh-ticket .stub span { font-size: 1.8rem; line-height: 1; display: block; } .pl-course.sh-ticket .stub small { font-size: .6rem; letter-spacing: .1em; }
.pl-cnt { min-width: 48px; height: 48px; border-radius: 8px; background: var(--paper); color: var(--text); display: grid; place-items: center; font-family: var(--font-head); font-weight: 800;
  border: 1.5px solid var(--accent); box-shadow: 3px 3px 0 var(--accent); transform: rotate(-4deg); flex: none; }

/* phone mock-up */
.pl-phone { position: relative; width: 270px; margin: 0 auto 1.6rem; border: 10px solid var(--deep); border-radius: 42px; background: var(--paper); padding: 30px 14px 16px; box-shadow: 10px 12px 0 color-mix(in srgb, var(--accent) 22%, transparent); transform: rotate(2deg); }
.pl-phone::before { content: ""; position: absolute; top: 8px; left: 50%; width: 86px; height: 20px; border-radius: 20px; background: var(--deep); transform: translateX(-50%); }
.pl-phone .ph-h { display: flex; justify-content: space-between; font-family: var(--font-head); font-weight: 800; font-size: .72rem; text-transform: uppercase; margin-bottom: .5rem; }
.pl-mini { display: grid; grid-template-columns: repeat(7, 1fr); gap: 2px; text-align: center; font-size: .66rem; border: 1px solid var(--border); border-radius: 12px; padding: 6px; }
.pl-mini b { color: var(--muted); font-size: .56rem; font-weight: 700; }
.pl-mini span { padding: 4px 0; border-radius: 50%; } .pl-mini span.o { color: var(--border); }
.pl-mini span.on { background: var(--soft); font-weight: 800; }
.pl-mini span.today { outline: 1.5px solid var(--accent); }
.pl-phone .ph-ev { margin-top: .6rem; border-radius: 14px; padding: .5rem .7rem; font-size: .75rem; background: var(--note1); border-left: 4px solid var(--accent); }
.pl-phone .ph-ev b { display: block; font-size: .7rem; text-transform: uppercase; }

/* lined notebook paper (to-do) */
.st-key-pl-todo, .st-key-pl-todo-case { position: relative; background: linear-gradient(90deg, transparent 40px, var(--popdeep) 40px 42px, transparent 42px),
  repeating-linear-gradient(180deg, var(--paper) 0 33px, var(--ink-line) 33px 34px); border-radius: 4px 4px 18px 4px;
  padding: 1.4rem 1rem 1.1rem 3.3rem !important; box-shadow: 0 12px 20px -14px rgba(31,43,59,.55); transform: rotate(-.8deg); margin: .6rem .2rem 1rem; }
.st-key-pl-todo::before, .st-key-pl-todo-case::before { content: ""; position: absolute; top: -12px; left: 38%; width: 96px; height: 24px; transform: rotate(-4deg);
  background: repeating-linear-gradient(45deg, var(--pop) 0 6px, var(--note2) 6px 12px); opacity: .9; }
.st-key-pl-todo [data-testid="stCheckbox"] p, .st-key-pl-todo-case [data-testid="stCheckbox"] p { font-family: var(--font-body) !important; font-size: .95rem !important; font-weight: 600; line-height: 1.35 !important; color: var(--text) !important; }

/* speech-bubble dark card */
.pl-dark { position: relative; background: var(--accent); color: #fff; border-radius: 26px 26px 26px 4px; padding: 1.2rem 1.3rem 1.3rem; margin: .9rem 0 1.4rem; }
.pl-dark::after { content: ""; position: absolute; left: 0; bottom: -16px; width: 26px; height: 18px; background: var(--accent); clip-path: polygon(0 0, 100% 0, 0 100%); }
.pl-dark h4 { font-family: var(--font-head); text-transform: uppercase; font-size: .8rem; letter-spacing: .08em; margin: 0 0 .5rem; color: #fff; }
.pl-dark .big { font-family: var(--font-head); font-size: 2rem; font-weight: 800; }
.pl-dark p { margin: .2rem 0 0; font-size: .82rem; opacity: .85; }
.pl-bars { display: flex; gap: 9px; align-items: flex-end; height: 76px; float: right; margin: -.2rem 0 26px 1rem; }
.pl-bars i { width: 13px; border-radius: 13px; background: rgba(255,255,255,.92); position: relative; }
.pl-bars i::after { content: ""; position: absolute; left: 0; right: 0; bottom: -18px; height: 13px; border-radius: 50%; background: #fff; }
.pl-ribbonline { position: relative; height: 54px; margin: 1rem .5rem .2rem; }
.pl-ribbonline::before { content: ""; position: absolute; left: 0; right: 0; top: 20px; height: 3px; background: repeating-linear-gradient(90deg, #fff 0 8px, transparent 8px 13px); }
.pl-ribbonline .end { position: absolute; top: 10px; width: 22px; height: 22px; border-radius: 50%; border: 3px solid #fff; background: var(--accent); }
.pl-ribbonline .tick { position: absolute; top: 14px; width: 14px; height: 14px; margin-left: -7px; border-radius: 4px; transform: rotate(45deg); background: #fff; }
.pl-ribbonline small { position: absolute; top: 38px; font-size: .7rem; opacity: .9; white-space: nowrap; }

/* ---------- calendar: spiral + torn edge ---------- */
.pl-calcard { position: relative; background: var(--paper); border-radius: 6px 6px 0 0; padding: 2rem 1.2rem 2.2rem; margin-top: 18px; box-shadow: var(--shadow);
  -webkit-mask: conic-gradient(from -45deg at bottom, #0000, #000 1deg 89deg, #0000 90deg) 50% / 20px 100%;
          mask: conic-gradient(from -45deg at bottom, #0000, #000 1deg 89deg, #0000 90deg) 50% / 20px 100%; }
.pl-spiral { position: absolute; left: 24px; right: 24px; top: -18px; height: 40px; background: var(--dd-ring) 0 0 / 38px 40px repeat-x; z-index: 2; }
.pl-calhead { display: flex; align-items: baseline; gap: 14px; }
.pl-calhead h3 { font-family: var(--hand) !important; font-size: 2.3rem !important; color: var(--accent) !important; margin: 0 !important; font-weight: 700 !important; text-transform: none !important; }
.pl-calhead span { font-size: .8rem; color: var(--muted); }
.pl-cal { width: 100%; border-collapse: separate; border-spacing: 6px; table-layout: fixed; }
.pl-cal th { font-family: var(--font-head); font-size: .68rem; text-transform: uppercase; letter-spacing: .1em; color: var(--muted); padding: .3rem 0; font-weight: 700; }
.pl-cal td { height: 76px; vertical-align: top; padding: 6px 8px; font-size: .82rem; color: var(--text); border-radius: 12px; background: var(--bgc); }
.pl-cal td.out { color: var(--border); background: transparent; outline: 1px dashed var(--border); }
.pl-cal td .n { display: inline-grid; place-items: center; width: 28px; height: 28px; }
.pl-cal td.has { background: var(--note1); }
.pl-cal td.has .n { font-weight: 800; background: var(--soft); border-radius: 46% 54% 40% 60% / 55% 42% 58% 45%; }
.pl-cal td.sel { background: var(--paper); outline: 2px solid var(--accent); box-shadow: 4px 4px 0 var(--accent); transform: rotate(-2deg); }
.pl-cal td.sel .n { background: var(--accent); color: #fff; border-radius: 9px; }
.pl-cal .dots { display: flex; flex-wrap: wrap; gap: 3px; margin-top: 4px; }
.pl-cal .dots i { width: 9px; height: 9px; background: var(--c); border-radius: 2px; transform: rotate(45deg); }
.pl-cal .lbl { display: block; font-family: var(--font-body); font-weight: 700; font-size: .72rem; color: var(--accent); white-space: nowrap; overflow: hidden; text-overflow: ellipsis; margin-top: 1px; line-height: 1; }

/* week = sticky notes */
.pl-week { display: grid; grid-template-columns: repeat(7, 1fr); gap: 12px; padding-top: 10px; }
.pl-week > div { position: relative; padding: 1rem .6rem .6rem; min-height: 150px; font-size: .8rem; box-shadow: 0 10px 14px -12px rgba(31,43,59,.6); }
.pl-week > div:nth-child(odd) { transform: rotate(-1.6deg); background: var(--note2); } .pl-week > div:nth-child(even) { transform: rotate(1.3deg); background: var(--note1); }
.pl-week > div:nth-child(3n) { background: var(--note3); }
.pl-week > div::before { content: ""; position: absolute; top: -8px; left: 30%; width: 44px; height: 16px; background: rgba(255,255,255,.65); border: 1px solid rgba(31,43,59,.12); transform: rotate(-3deg); }
.pl-week > div.sel { outline: 2px solid var(--accent); }
.pl-week b { font-family: var(--hand); font-size: 1.3rem; color: var(--accent); display: block; margin-bottom: .3rem; }
.pl-week a { display: block; padding: 4px 7px; margin: 5px 0; border-left: 3px solid var(--c); font-size: .84rem; font-weight: 600; line-height: 1.35; color: var(--text) !important; text-decoration: none !important; background: rgba(255,255,255,.45); border-radius: 0 6px 6px 0; }
.pl-week a:hover { background: var(--paper); }

/* events = index cards with a paper clip */
.pl-ev { position: relative; border-radius: 4px 4px 14px 4px; padding: 1.3rem 1rem .9rem 2.3rem; margin: 0 0 1rem; color: var(--text);
  background: linear-gradient(90deg, transparent 22px, var(--popdeep) 22px 24px, transparent 24px), repeating-linear-gradient(180deg, var(--paper) 0 27px, var(--ink-line) 27px 28px);
  box-shadow: 0 10px 18px -14px rgba(31,43,59,.6); }
.pl-ev::before { content: ""; position: absolute; right: 18px; top: -16px; width: 22px; height: 52px; background: var(--dd-clip) center / contain no-repeat; transform: rotate(8deg); }
.pl-ev:nth-child(even) { transform: rotate(.6deg); } .pl-ev:nth-child(odd) { transform: rotate(-.4deg); }
.pl-ev .row { display: flex; gap: 10px; align-items: center; font-size: .84rem; margin: .25rem 0; }
.pl-ev .row i { font-style: normal; width: 24px; height: 24px; border-radius: 7px; display: grid; place-items: center; background: var(--accent); color: #fff; font-size: .7rem; flex: none; transform: rotate(-6deg); }
.pl-ev p { margin: .5rem 0 .5rem; font-size: 1rem; line-height: 1.55; font-weight: 600; color: var(--text); }
.pl-ev .tlx-quote, .pl-ev .tlx-quote * { font-family: var(--font-body) !important; font-size: .9rem; line-height: 1.5; }
.tlx-reader { font-family: var(--font-body) !important; font-size: .95rem !important; }
.pl-ev.undated { background: linear-gradient(90deg, transparent 22px, var(--popdeep) 22px 24px, transparent 24px), repeating-linear-gradient(180deg, var(--note2) 0 25px, color-mix(in srgb, var(--popdeep) 35%, transparent) 25px 26px); }
.pl-ticketlist { padding-top: 8px; }

/* event-type cards (mixed shapes) */
.pl-types { display: flex; flex-direction: column; gap: 14px; padding-top: 6px; }
.pl-type { position: relative; border-radius: 20px; padding: 1rem 1.1rem; display: grid; grid-template-columns: 58px 1fr 54px; gap: 14px; align-items: center;
  background: var(--soft); color: var(--text); }
.pl-type.dark { background: var(--accent); color: #fff; }
.pl-type.sh-capsule { padding-left: .6rem; }
.pl-type.sh-capsule .ill { border-radius: 50%; }
.pl-type .ill { width: 56px; height: 56px; border-radius: 16px; background: rgba(255,255,255,.65); display: grid; place-items: center; font-size: 1.6rem; border: 1.5px solid currentColor; }
.pl-type.sh-ticket { grid-template-columns: 58px 1fr 70px; padding-left: 1.4rem; }
.pl-type.sh-ticket .pl-cnt { transform: none; box-shadow: none; border: 0; background: transparent; color: inherit; border-left: 2px dashed currentColor; border-radius: 0; height: 56px; font-size: 1.4rem; }
.pl-type b { font-family: var(--font-head); text-transform: uppercase; font-size: 1rem; letter-spacing: .03em; display: block; }
.pl-type small { font-size: .78rem; opacity: .85; }
.pl-type .bar { height: 6px; border-radius: 6px; background: rgba(255,255,255,.55); margin-top: .5rem; overflow: hidden; }
.pl-type .bar i { display: block; height: 100%; background: currentColor; border-radius: 6px; }

/* evidence meters: ring · gauge · battery · dots */
.pl-meter { display: grid; grid-template-columns: 1fr 86px; align-items: center; gap: 12px; padding: .8rem .2rem; border-bottom: 1.5px dashed var(--border); }
.pl-meter:last-child { border-bottom: 0; }
.pl-meter b { font-family: var(--font-head); text-transform: uppercase; font-size: .84rem; letter-spacing: .02em; display: block; color: var(--text); }
.pl-meter small { color: var(--muted); font-size: .76rem; }
.pl-meter .w { display: grid; place-items: center; font-size: .74rem; font-weight: 800; color: var(--text); }
.m-ring { width: 56px; height: 56px; border-radius: 50%; display: grid; place-items: center; background: radial-gradient(closest-side, var(--surface) 70%, transparent 72% 100%), conic-gradient(var(--accent) calc(var(--p) * 1%), var(--border) 0); }
.m-gauge { position: relative; width: 78px; height: 40px; border-radius: 78px 78px 0 0; background: conic-gradient(from -90deg at 50% 100%, var(--accent) calc(var(--p) * 1.8deg), var(--border) 0 180deg, transparent 180deg);
  -webkit-mask: radial-gradient(circle at 50% 100%, transparent 24px, #000 25px); mask: radial-gradient(circle at 50% 100%, transparent 24px, #000 25px); }
.m-gauge + span { margin-top: -14px; }
.m-batt { position: relative; width: 70px; height: 30px; border: 2.5px solid var(--accent); border-radius: 7px; padding: 3px; }
.m-batt::after { content: ""; position: absolute; right: -8px; top: 8px; width: 5px; height: 10px; background: var(--accent); border-radius: 0 3px 3px 0; }
.m-batt i { display: block; height: 100%; width: calc(var(--p) * 1%); border-radius: 3px; background: repeating-linear-gradient(90deg, var(--accent) 0 9px, transparent 9px 11px); }
.m-dots { display: grid; grid-template-columns: repeat(5, 10px); gap: 5px; }
.m-dots i { width: 10px; height: 10px; border-radius: 50%; border: 1.5px solid var(--accent); }
.m-dots i.on { background: var(--accent); }
.pl-sw-grid { display: grid; grid-template-columns: repeat(4, 1fr); gap: 8px; margin: .2rem 0 .5rem; }
.pl-sw { border: 1.5px solid var(--border); border-radius: 10px; padding: 6px; background: var(--paper); font-size: .66rem; font-weight: 700; text-align: center; color: var(--text); }
.pl-sw.on { border-color: var(--accent); box-shadow: 2px 2px 0 var(--accent); }
.pl-sw span { display: flex; height: 26px; border-radius: 6px; overflow: hidden; margin-bottom: 4px; }
.pl-sw span i { flex: 1; }

/* ---------- back / forward ---------- */
.st-key-pl-hist { gap: .5rem !important; margin: -.6rem 0 .4rem .3rem; }
.st-key-pl-hist [data-testid="stElementContainer"] { width: auto !important; flex: 0 0 auto; }
.st-key-pl-rail .st-key-pl-hist button { min-height: 36px !important; border-radius: 50% 50% 50% 14px !important; background: var(--paper) !important; border: 1.5px solid var(--accent) !important;
  box-shadow: 2px 2px 0 var(--accent) !important; color: var(--accent) !important; padding: 0 !important; width: 40px !important; }
.st-key-pl-rail .st-key-pl-hist button:disabled { opacity: .35; box-shadow: none !important; }
.st-key-pl-rail .st-key-pl-hist button:not(:disabled):active { transform: translate(2px, 2px); box-shadow: none !important; }

/* ---------- profile chip (the whole chip opens the profile popover) ---------- */
.st-key-pl-profile { position: relative; }
.st-key-pl-profile [data-testid="stPopover"] { position: absolute; inset: 0; z-index: 2; }
.st-key-pl-profile [data-testid="stPopover"] > div, .st-key-pl-profile [data-testid="stPopoverButton"] { width: 100% !important; height: 100% !important; opacity: 0; cursor: pointer; }
.st-key-pl-profile:hover .pl-user i { transform: rotate(-8deg) scale(1.06); }
.pl-user { cursor: pointer; padding: 6px 10px; border-radius: 16px; transition: background .2s; }
.st-key-pl-profile:hover .pl-user { background: color-mix(in srgb, var(--soft) 70%, transparent); }
.pl-user i { transition: transform .2s; font-size: 1rem; }
.pl-user .edit { font-size: .68rem; color: var(--accent); font-weight: 700; }

/* ---------- greeting bubble + pencil ---------- */
.st-key-pl-bubblebox { align-items: center !important; gap: .5rem !important; margin-top: .55rem; }
.st-key-pl-bubblebox [data-testid="stElementContainer"] { width: auto !important; flex: 0 0 auto; }
.st-key-pl-bubblebox [data-testid="stPopoverButton"] [data-testid="stIconMaterial"] { display: none; }
.st-key-pl-bubblebox .pl-bubble { margin-top: 0; font-family: var(--font-body); font-size: 1rem; font-weight: 700; }
.st-key-pl-bubblebox [data-testid="stPopoverButton"] { width: 38px !important; min-height: 38px !important; padding: 0 !important; border-radius: 12px 12px 12px 3px !important;
  background: var(--pop) !important; border: 1.5px solid var(--popdeep) !important; box-shadow: 2px 2px 0 var(--popdeep) !important; transform: rotate(-6deg); }
.st-key-pl-bubblebox [data-testid="stPopoverButton"]:hover { transform: rotate(4deg) scale(1.05); }
.st-key-pl-bubblebox [data-testid="stPopoverButton"] svg { display: none; }
.st-key-pl-bubblebox [data-testid="stPopover"] { width: auto !important; }

/* ---------- event-type guide chips (home) ---------- */
.st-key-pl-typeguide { gap: 10px !important; margin: .2rem 0 1.1rem; }
.st-key-pl-typeguide [data-testid="stElementContainer"] { width: auto !important; }
.st-key-pl-typeguide button { background: var(--paper) !important; border: 1.5px solid var(--accent) !important; color: var(--text) !important; font-weight: 700 !important;
  box-shadow: 3px 3px 0 color-mix(in srgb, var(--accent) 45%, transparent) !important; padding: .35rem .9rem !important; }
.st-key-pl-typeguide [data-testid="stElementContainer"]:nth-child(4n+1) button { border-radius: 999px !important; }
.st-key-pl-typeguide [data-testid="stElementContainer"]:nth-child(4n+2) button { border-radius: 4px 16px 4px 16px !important; background: var(--note1) !important; }
.st-key-pl-typeguide [data-testid="stElementContainer"]:nth-child(4n+3) button { border-radius: 12px 12px 12px 2px !important; transform: rotate(-1.5deg); }
.st-key-pl-typeguide [data-testid="stElementContainer"]:nth-child(4n) button { border-radius: 6px !important; background: var(--note2) !important; border-style: dashed !important; }
.st-key-pl-typeguide button:hover { transform: translate(-1px, -2px) rotate(-1deg); }
.pl-guide { display: grid; grid-template-columns: 92px 1fr; gap: 18px; align-items: start; }
.pl-guide .big { width: 88px; height: 88px; border-radius: 28px 28px 28px 6px; display: grid; place-items: center; font-size: 2.6rem; background: var(--note1); border: 2px solid var(--accent); box-shadow: 4px 4px 0 var(--accent); transform: rotate(-4deg); }
.pl-guide h3 { margin: 0 0 .2rem !important; font-size: 1.3rem !important; text-transform: uppercase; }
.pl-guide p { margin: .3rem 0 .6rem; line-height: 1.55; font-size: .98rem; }
.pl-guide .lab { font-family: var(--font-head); font-size: .7rem; font-weight: 800; letter-spacing: .1em; color: var(--accent); text-transform: uppercase; margin-top: .7rem; }
.pl-guide ul { margin: .2rem 0 .4rem 1.1rem; padding: 0; } .pl-guide li { margin: .15rem 0; line-height: 1.45; }
.pl-guide .ex { background: var(--note1); border-left: 4px solid var(--c, var(--accent)); border-radius: 0 10px 10px 0; padding: .4rem .7rem; margin: .35rem 0; font-size: .9rem; }
.pl-guide .note { font-size: .78rem; color: var(--muted); margin-top: .8rem; }

/* ---------- calendar hover preview ---------- */
.pl-cal td { position: relative; }
.pl-cal td .n a { color: inherit !important; text-decoration: none !important; display: inline-grid; place-items: center; width: 100%; height: 100%; }
.pl-cal td.has { cursor: pointer; }
.pl-cal td.has:hover { z-index: 6; outline: 2px solid var(--accent); }
.pl-tip { display: none; position: absolute; z-index: 40; top: calc(100% - 8px); left: 50%; transform: translateX(-50%); width: 270px; text-align: left; white-space: normal;
  background: var(--paper); color: var(--text); border: 1.5px solid var(--accent); border-radius: 14px 14px 14px 4px; padding: .55rem .75rem; font-size: .8rem; line-height: 1.4;
  box-shadow: 4px 5px 0 color-mix(in srgb, var(--accent) 30%, transparent), 0 14px 28px -16px rgba(0,0,0,.45); }
.pl-cal td.up .pl-tip { top: auto; bottom: calc(100% - 8px); border-radius: 14px 14px 4px 14px; }
.pl-cal td.l .pl-tip { left: -4px; transform: none; } .pl-cal td.r .pl-tip { left: auto; right: -4px; transform: none; }
.pl-cal td.has:hover .pl-tip, .pl-cal td.has:focus-within .pl-tip { display: block; animation: pl-pop .14s ease-out; }
@keyframes pl-pop { from { opacity: 0; margin-top: 4px; } to { opacity: 1; margin-top: 0; } }
.pl-tip .h { font-family: var(--font-head); font-weight: 800; font-size: .7rem; letter-spacing: .08em; text-transform: uppercase; color: var(--accent); margin-bottom: .2rem; }
.pl-tip .te { padding: .4rem 0; border-top: 1.5px dashed var(--border); } .pl-tip .te:first-of-type { border-top: 0; }
.pl-tip .te b { display: block; font-size: .74rem; } .pl-tip .te span { display: block; font-weight: 600; margin: .1rem 0 .2rem; }
.pl-tip .te small { color: var(--muted); display: block; }
.pl-tip a { color: var(--accent) !important; font-weight: 800; text-decoration: none !important; }
.pl-tip a:hover { text-decoration: underline !important; }

/* ---------- computer screen for JSON / JSONL ---------- */
.pl-monitor { margin: 1.2rem auto .4rem; max-width: 1120px; }
.pl-monitor .bezel { position: relative; background: var(--deep); border-radius: 24px; padding: 14px 14px 34px; box-shadow: 8px 10px 0 color-mix(in srgb, var(--deep) 25%, transparent); }
.pl-monitor .bezel::after { content: ""; position: absolute; bottom: 12px; left: 50%; width: 9px; height: 9px; margin-left: -4px; border-radius: 50%; background: var(--pop); box-shadow: 0 0 8px var(--pop); }
.pl-monitor .bezel::before { content: "TIMELINE · OS"; position: absolute; bottom: 9px; left: 22px; font-family: var(--font-head); font-weight: 800; font-size: .6rem; letter-spacing: .18em; color: rgba(255,255,255,.55); }
.pl-monitor .screen { background: var(--paper); border-radius: 12px; overflow: hidden; }
.pl-monitor .bar { display: flex; align-items: center; gap: 7px; padding: .5rem .85rem; background: var(--soft); border-bottom: 1.5px solid var(--border); font-family: var(--font-mono); font-size: .76rem; color: var(--text); }
.pl-monitor .bar i { width: 11px; height: 11px; border-radius: 50%; background: var(--popdeep); } .pl-monitor .bar i + i { background: var(--mid); } .pl-monitor .bar i + i + i { background: var(--deep); }
.pl-monitor .bar span { margin-left: .5rem; font-weight: 600; } .pl-monitor .bar em { margin-left: auto; font-style: normal; color: var(--muted); }
.pl-monitor .scroll { max-height: 66vh; overflow-y: auto; overflow-x: hidden; padding: .8rem .9rem 1rem; }
.pl-monitor .neck { width: 96px; height: 44px; margin: 0 auto; background: linear-gradient(90deg, color-mix(in srgb, var(--deep) 85%, #000), var(--deep), color-mix(in srgb, var(--deep) 85%, #000)); clip-path: polygon(20% 0, 80% 0, 100% 100%, 0 100%); }
.pl-monitor .foot { width: 260px; height: 14px; margin: 0 auto; border-radius: 12px 12px 4px 4px; background: var(--deep); box-shadow: 0 10px 14px -8px rgba(0,0,0,.35); }
@media (max-width: 900px) { .st-key-pl-rail { min-height: auto; } .pl-week { grid-template-columns: 1fr 1fr; } .pl-cal td { height: 52px; } .pl-band .pl-art { opacity: .35; } }
""",
}


# ---------------------------------------------------------------------------
# Line-art doodles, drawn as SVG and used as CSS background images (Streamlit's
# HTML element strips inline <svg>, but CSS images work). Colors follow the
# current color variation.
# ---------------------------------------------------------------------------
def _svg(body: str, w: int, h: int, ink: str) -> str:
    s = (f"<svg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 {w} {h}' fill='none' stroke='{ink}' "
         f"stroke-width='2.4' stroke-linecap='round' stroke-linejoin='round'>{body}</svg>")
    return 'url("data:image/svg+xml,' + quote(s) + '")'


def story() -> dict:
    v = int(core.setting("v"))
    return COLOR_STORIES[v if v < len(COLOR_STORIES) else 0]


def story_css() -> str:
    """Theme variables for the current color story (on top of core's tokens)."""
    t = story()
    tok = {
        "--bg": f"radial-gradient(900px 600px at 100% 0%, {t['note1']} 0%, transparent 65%), linear-gradient(180deg, {t['bg']}, {t['bg']})",
        "--bgc": t["bg"], "--surface": t["paper"], "--surface-solid": t["paper"], "--surface-2": t["paper"], "--field": t["paper"],
        "--border": t["border"], "--text": t["text"], "--muted": t["muted"], "--sidebar": t["note1"], "--code-bg": t["text"],
        "--deep": t["deep"], "--soft": t["soft"], "--mid": t["mid"], "--pop": t["pop"], "--popdeep": t["popdeep"],
        "--note1": t["note1"], "--note2": t["note2"], "--note3": t["note3"], "--paper": t["paper"],
        "--ink-line": f"color-mix(in srgb, {t['border']} 45%, {t['paper']})",
        "--shadow": f"0 10px 30px -22px color-mix(in srgb, {t['deep']} 65%, transparent)",
    }
    return "<style>:root{" + "".join(f"{k}:{v};" for k, v in tok.items()) + "}" + DENSITY_CSS[core.setting("density")] + "</style>"


# Comfy vs Compact: real differences in text size, padding, gaps and calendar height.
DENSITY_CSS = {
    "cozy": """
html { font-size: calc(16.5px * var(--scale)); }
[data-testid="stVerticalBlock"] { gap: 1.05rem; }
.pl-course { padding: 1.3rem 1.5rem; margin-bottom: 26px; }
.pl-cal td { height: 84px; }
.pl-week > div { min-height: 170px; }
""",
    "compact": """
html { font-size: calc(14.5px * var(--scale)); }
[data-testid="stMainBlockContainer"] { padding-top: .9rem !important; }
[data-testid="stVerticalBlock"] { gap: .45rem !important; }
[data-testid="stHorizontalBlock"] { gap: .7rem !important; }
.pl-hello h1 { font-size: 1.45rem; } .pl-bubble { padding: .15rem .7rem; }
.pl-band { height: 122px; margin: .2rem 0 .6rem; } .pl-band .t { top: .8rem; } .pl-band .t b { font-size: 1.1rem; } .pl-band .pl-art { transform: scale(.72); transform-origin: top right; }
.pl-card { padding: .7rem .85rem; border-radius: 16px; }
.pl-course { padding: .6rem .95rem; margin-bottom: 12px; border-radius: 14px; } .pl-course.sh-folder { margin-top: 26px; }
.pl-course .bar { margin-top: .4rem; } .pl-course .go { margin-top: .25rem; }
.pl-course.sh-ticket .main { padding: .6rem .95rem .6rem 1.3rem; }
.pl-cnt { min-width: 38px; height: 38px; }
.pl-calcard { padding: 1.5rem .8rem 1.7rem; }
.pl-cal { border-spacing: 3px; } .pl-cal td { height: 50px; padding: 3px 5px; border-radius: 8px; } .pl-cal td .n { width: 22px; height: 22px; }
.pl-week { gap: 8px; } .pl-week > div { min-height: 104px; padding: .7rem .45rem .45rem; } .pl-week a { padding: 2px 5px; margin: 3px 0; }
.pl-ev { padding: .85rem .75rem .55rem 2.1rem; margin-bottom: .6rem; } .pl-ev p { margin: .3rem 0; font-size: .92rem; }
.pl-types { gap: 8px; } .pl-type { padding: .5rem .8rem; grid-template-columns: 42px 1fr 46px; gap: 10px; } .pl-type .ill { width: 40px; height: 40px; font-size: 1.15rem; border-radius: 12px; }
.pl-type .pl-cnt { min-width: 34px; height: 34px; }
.pl-meter { padding: .45rem .2rem; } .m-ring { width: 44px; height: 44px; }
.pl-dark { padding: .8rem 1rem; margin: .5rem 0 1rem; } .pl-dark .big { font-size: 1.5rem; }
.pl-phone { width: 220px; padding: 26px 10px 12px; border-width: 8px; }
.st-key-pl-todo, .st-key-pl-todo-case { padding: 1rem .8rem .8rem 3rem !important; background: linear-gradient(90deg, transparent 40px, var(--popdeep) 40px 42px, transparent 42px),
  repeating-linear-gradient(180deg, var(--paper) 0 26px, var(--ink-line) 26px 27px) !important; }
.pl-monitor .scroll { max-height: 74vh; padding: .5rem .6rem; } .tlx-json { font-size: .74rem; line-height: 1.45; }
""",
}


def swatches() -> str:
    cur = story()["name"]
    return '<div class="pl-sw-grid">' + "".join(
        f'<div class="pl-sw {"on" if t["name"] == cur else ""}"><span>'
        + "".join(f'<i style="background:{t[r]}"></i>' for r in ("deep", "mid", "soft", "pop"))
        + f'</span>{esc(t["name"])}</div>' for t in COLOR_STORIES) + "</div>"


def story_picker(key: str) -> None:
    wkey = f"{key}-{core.setting('v')}"
    st.pills("Color story", [str(i) for i in range(len(COLOR_STORIES))], default=core.setting("v"),
             format_func=lambda i: COLOR_STORIES[int(i)]["name"], key=wkey, on_change=core._sync, args=("v", wkey))


def look_menu() -> None:
    with st.popover("Look", icon=":material/palette:", width="stretch"):
        st.markdown("**Color story** — same calm tone, different colors")
        st.html(swatches())
        story_picker("pl-look")
        c1, c2 = st.columns(2)
        c1.segmented_control("Text size", core.SETTING_CHOICES["size"], format_func={"S": "A−", "M": "A", "L": "A+"}.get,
                             default=core.setting("size"), key="w_size", on_change=core._sync, args=("size", "w_size"))
        c2.segmented_control("Spacing", core.SETTING_CHOICES["density"], format_func={"cozy": "Comfy", "compact": "Compact"}.get,
                             default=core.setting("density"), key="w_density", on_change=core._sync, args=("density", "w_density"))
        st.toggle("Animations", value=core.setting("motion") == "on", key="w_motion", on_change=core._sync, args=("motion", "w_motion"))
        st.caption("Saved in the page link — copy the URL to share this exact look.")


def doodle_css() -> str:
    t = story()
    ink, soft, paper, bgc, muted = t["deep"], t["mid"], t["paper"], t["bg"], t["muted"]
    f = f"fill='{soft}'"
    orbit_dots = "".join(
        f"<circle cx='{cx + r * math.cos(math.radians(a)):.0f}' cy='{cy + r * math.sin(math.radians(a)):.0f}' r='{rr}' fill='{paper}' stroke='{ink}' stroke-opacity='.35'/>"
        for cx, cy, r, a, rr in [(980, 40, 330, 140, 9), (980, 40, 330, 205, 6), (980, 40, 230, 160, 7), (120, 520, 420, -40, 8), (120, 520, 420, -70, 5)])
    docs = {
        "orbit": _svg(f"<g stroke-opacity='.35' stroke-width='1.4'><circle cx='980' cy='40' r='330'/><circle cx='980' cy='40' r='230'/><circle cx='120' cy='520' r='420'/></g>{orbit_dots}", 1200, 300, ink),
        "code": _svg(f"<rect x='18' y='4' width='170' height='112' rx='12' fill='{paper}' stroke-opacity='.45'/>"
                     f"<rect x='6' y='22' width='170' height='112' rx='12' fill='{paper}'/><path d='M6 46 h170'/>"
                     f"<circle cx='22' cy='34' r='4' {f}/><circle cx='36' cy='34' r='4'/><circle cx='50' cy='34' r='4'/>"
                     f"<path d='M24 64 h52 M24 80 h78 M38 96 h44 M24 112 h30' stroke='{ink}' stroke-opacity='.7'/>"
                     f"<rect x='22' y='60' width='14' height='8' rx='3' {f} stroke='none'/>"
                     f"<path d='M132 66 q-8 0-8 8 v6 q0 6-6 6 q6 0 6 6 v6 q0 8 8 8'/><path d='M152 66 q8 0 8 8 v6 q0 6 6 6 q-6 0-6 6 v6 q0 8-8 8'/>"
                     f"<path d='M137 86 h1 M142 86 h1 M147 86 h1' stroke-width='3.5'/>", 200, 140, ink),
        "mag": _svg(f"<path d='M20 10 h64 l26 26 v96 q0 6-6 6 h-84 q-6 0-6-6 v-116 q0-6 6-6z' fill='{paper}'/><path d='M84 10 v26 h26'/>"
                    f"<path d='M32 56 h50 M32 70 h60 M32 84 h40' stroke-opacity='.7'/>"
                    f"<circle cx='90' cy='106' r='20' {f} fill-opacity='.6'/><path d='M104 120 l18 18' stroke-width='6'/>", 140, 150, ink),
        "folder": _svg(f"<path d='M44 24 v-14 q0-4 4-4 h52 q4 0 4 4 v22' fill='{paper}'/><path d='M30 30 v-10 q0-4 4-4 h40' fill='{paper}'/>"
                       f"<path d='M14 36 q0-8 8-8 h34 l10 10 h70 q8 0 8 8 v54 q0 8-8 8 h-114 q-8 0-8-8z' {f}/>"
                       f"<path d='M58 74 h44 M58 84 h28'/>", 160, 112, ink),
        "plane": _svg(f"<path d='M110 30 L176 8 L140 60 L128 40 Z' fill='{paper}'/><path d='M176 8 L128 40'/>"
                      f"<path d='M104 38 C 70 52, 64 82, 34 72 S 6 60, 8 84' stroke-dasharray='5 8' stroke-opacity='.7'/>", 180, 92, ink),
        "spark": _svg(f"<path d='M20 2 C22 14 26 18 38 20 C26 22 22 26 20 38 C18 26 14 22 2 20 C14 18 18 14 20 2Z' {f}/>", 40, 40, ink),
        "squig": _svg("<path d='M2 8 q13 -9 26 0 t26 0 t26 0 t26 0 t26 0 t26 0 t26 0 t26 0' stroke-width='3'/>", 220, 14, soft),
        "clip": _svg("<path d='M16 10 v34 q0 9-6 9 q-6 0-6-9 v-36 q0-7 5-7 q5 0 5 7 v32 q0 4-2 4 q-2 0-2-4 v-28' stroke-width='2.2'/>", 22, 56, muted),
        "ring": _svg(f"<ellipse cx='19' cy='32' rx='6' ry='5' fill='{bgc}' stroke='{ink}' stroke-width='1.8'/>"
                     f"<path d='M19 31 V12 q0-9 7-9' stroke='{muted}' stroke-width='3.4'/><path d='M19 31 V12 q0-9 7-9' stroke='{paper}' stroke-width='1.2'/>", 38, 40, ink),
    }
    return "<style>:root{" + "".join(f"--dd-{k}:{v};" for k, v in docs.items()) + "}</style>"


# ---------------------------------------------------------------------------
# Profile + greeting (saved in this session and in the page link)
# ---------------------------------------------------------------------------
PROFILE_DEFAULTS = {"pn": "", "pr": "Claims reviewer", "pe": "", "pa": "", "pb": "time to run your claim!"}


def init_profile() -> None:
    for k, d in PROFILE_DEFAULTS.items():
        if f"prof-{k}" not in st.session_state:
            st.session_state[f"prof-{k}"] = st.query_params.get(k, d)[:120]
    keep = {k: st.session_state[f"prof-{k}"] for k in PROFILE_DEFAULTS if st.session_state[f"prof-{k}"] != PROFILE_DEFAULTS[k]}
    st.session_state["keep_params"] = keep  # core adds these to every case / home link


def prof(k: str) -> str:
    return st.session_state.get(f"prof-{k}", PROFILE_DEFAULTS[k])


def _in_key(k: str) -> str:
    # a fresh widget key after each save/reset, so the boxes always show the saved value
    return f"prof-in-{k}-{st.session_state.get('prof-ver', 0)}"


def _save_profile(keys: tuple) -> None:
    for k in keys:
        v = (st.session_state.get(_in_key(k)) or "").strip()[:120]
        st.session_state[f"prof-{k}"] = v if v or k in ("pn", "pe", "pa") else PROFILE_DEFAULTS[k]
        if st.session_state[f"prof-{k}"] != PROFILE_DEFAULTS[k]:
            st.query_params[k] = st.session_state[f"prof-{k}"]
        elif k in st.query_params:
            del st.query_params[k]
    st.session_state["prof-ver"] = st.session_state.get("prof-ver", 0) + 1
    st.toast("Saved ✓", icon=":material/check:")


def _reset_bubble() -> None:
    st.session_state[_in_key("pb")] = PROFILE_DEFAULTS["pb"]
    _save_profile(("pb",))


def initials() -> str:
    if prof("pa"):
        return prof("pa")[:3]
    name = prof("pn") or "Claims Reviewer"
    return "".join(w[0] for w in name.split()[:2]).upper() or "CR"


def profile_chip(mail_subject: str = "", mail_body: str = "") -> None:
    name = prof("pn") or "Add your name"
    with st.container(key="pl-profile"):
        st.html(f'<div class="pl-user"><div style="text-align:right"><b>{esc(name)}</b><small>{esc(prof("pr"))}'
                f'{" · " + esc(prof("pe")) if prof("pe") else ""}</small><span class="edit">✎ edit profile</span></div><i>{esc(initials())}</i></div>')
        with st.popover("Profile", width="stretch"):
            st.markdown("**Your profile** ✨")
            for k, label, ph in [("pn", "Name", "e.g. Mint"), ("pr", "Role", "e.g. Claims adjuster"),
                                 ("pe", "Email", "you@example.com"), ("pa", "Avatar (initials or an emoji)", "e.g. 🐱 or MN")]:
                st.text_input(label, value=prof(k), key=_in_key(k), placeholder=ph)
            st.button("Save profile", type="primary", width="stretch", icon=":material/check:",
                      on_click=_save_profile, args=(("pn", "pr", "pe", "pa"),), key="prof-save")
            email = prof("pe")
            if email and "@" in email:
                st.link_button(f"✉ Email {email}", f"mailto:{email}", width="stretch")
                if mail_body:
                    q = urlencode({"subject": mail_subject, "body": mail_body[:1800]}).replace("+", "%20")
                    st.link_button("✉ Email me this case summary", f"mailto:{email}?{q}", width="stretch")
            st.caption("Saved in this page's link — bookmark it to keep your profile.")


def greeting_bubble() -> None:
    with st.container(key="pl-bubblebox", horizontal=True):
        st.html(f'<span class="pl-bubble">{esc(prof("pb"))}</span>')
        with st.popover("✎", help="Edit this message"):
            st.text_input("Your message", value=prof("pb"), key=_in_key("pb"), max_chars=80)
            c1, c2 = st.columns(2)
            c1.button("Save", type="primary", width="stretch", on_click=_save_profile, args=(("pb",),), key="pb-save")
            c2.button("Reset", width="stretch", on_click=_reset_bubble, key="pb-reset")


# ---------------------------------------------------------------------------
# Back / forward history (like undo / redo for pages)
# ---------------------------------------------------------------------------
def here() -> tuple:
    if st.session_state.get("view") == "case" and st.session_state.get("timeline_id"):
        cid = st.session_state["timeline_id"]
        return ("case", cid, st.session_state.get(f"pl-page-{cid}", "Overview"))
    return ("home", None, st.session_state.get("pl-home-page", "My cases"))


def set_loc(loc: tuple) -> None:
    view, cid, page = loc
    st.session_state["view"] = view
    if view == "case":
        st.session_state["timeline_id"] = cid
        st.session_state[f"pl-page-{cid}"] = page
    else:
        st.session_state["pl-home-page"] = page


def apply_nav_extra() -> None:
    """Handle deep links from calendar previews and case cards (see core.handle_logo_nav)."""
    extra = st.session_state.pop("nav_extra", None)
    if not extra:
        return
    cid = st.session_state.get("timeline_id")
    if extra.get("from") and not st.session_state.get("pl-hist"):
        kind, _, page = extra["from"].partition("|")
        st.session_state["pl-hist"] = [("home", None, page or "My cases") if kind == "home" else ("case", cid, page or "Overview")]
        st.session_state["pl-hist-i"] = 0
    if extra.get("page"):
        st.session_state[f"pl-page-{cid}"] = extra["page"]
    if extra.get("src"):
        st.session_state[f"pl-reader-{cid}"] = extra["src"]
    if extra.get("day"):
        d = core.parse_date(extra["day"])
        if d:
            st.session_state[f"pl-day-{cid}"] = d
            st.session_state[f"pl-mode-{cid}"] = "Day"


def track_history() -> None:
    hist = st.session_state.setdefault("pl-hist", [])
    i = st.session_state.get("pl-hist-i", len(hist) - 1)
    cur = here()
    if hist and 0 <= i < len(hist) and hist[i] == cur:
        return
    del hist[i + 1:]
    hist.append(cur)
    del hist[:-40]
    st.session_state["pl-hist-i"] = len(hist) - 1


def jump(step: int) -> None:
    hist, i = st.session_state.get("pl-hist", []), st.session_state.get("pl-hist-i", 0)
    j = i + step
    if 0 <= j < len(hist):
        st.session_state["pl-hist-i"] = j
        set_loc(hist[j])


def history_arrows() -> None:
    hist, i = st.session_state.get("pl-hist", []), st.session_state.get("pl-hist-i", 0)
    with st.container(key="pl-hist", horizontal=True):
        st.button("", icon=":material/undo:", key="pl-back-h", type="tertiary", help="Back to the last page", disabled=i <= 0, on_click=jump, args=(-1,))
        st.button("", icon=":material/redo:", key="pl-fwd-h", type="tertiary", help="Forward again", disabled=i >= len(hist) - 1, on_click=jump, args=(1,))


# ---------------------------------------------------------------------------
# Event-type guide
# ---------------------------------------------------------------------------
TYPE_GUIDE = {
    "loss": ("The incident itself: when the damage or accident happened.",
             ["a crash, storm, fire, theft or leak", "“Date of loss”, “incident date”, “the hail on May 7”"],
             "Usually the first event. If the documents disagree about the date, the event gets a ⇄ conflict."),
    "contact": ("Someone reached someone: calls, emails, texts or letters between the insured, the adjuster, a shop or another party.",
                ["first notice of loss (the claim is reported)", "“Spoke with the insured”, “left a voicemail”, “sent a letter”"],
                "A contact that only plans something (e.g. books an inspection) is still a contact; the planned thing becomes its own event."),
    "inspection": ("Someone looked at the damage: an adjuster visit, an appraisal, a photo review or an engineer report.",
                   ["“Inspection completed at the body shop”", "“Appraiser reviewed photos”"],
                   "Planned inspections with a relative date (“two days after the call”) get an inferred date and are marked for review."),
    "estimate": ("A cost was written down but not paid yet: repair estimates, supplements, quotes or invoices.",
                 ["“Initial estimate $6,842.17”", "“Supplement after teardown”"],
                 "Amounts are copied exactly; if two pages show different totals the event gets a conflict."),
    "repair": ("Work on the car or property: repairs started, parts ordered, work finished, water mitigation.",
               ["“Repairs completed”", "“Parts on back-order”"],
               "If the documents never say when, the event stays undated — the date is never guessed."),
    "payment": ("Money moved: payments issued, deductibles applied, reimbursements or checks sent.",
                ["“Final payment $7,468.61 issued”", "“$500 deductible applied”"],
                "Money amounts are highlighted on every card."),
    "decision": ("The insurer decided something: coverage confirmed or denied, an estimate approved, liability, or the claim closed.",
                 ["“Coverage verified”", "“Supplement approved”"],
                 "Approving an estimate is a decision; the estimate itself is a separate estimate event."),
    "other": ("A real claim event that doesn't fit the other types.",
              ["towing, a rental car, the insured picking up the car", "a document being requested"],
              "Use the filters on the Evidence page to see only these."),
}


def guide_html(t: str, samples: list[str], count: int) -> str:
    what, looks, note = TYPE_GUIDE[t]
    ex = "".join(f'<div class="ex" style="--c:var(--t-{t})">{core.highlight_money(s)}</div>' for s in samples[:3]) \
        or '<div class="ex">No events of this type in your cases yet.</div>'
    return (f'<div class="pl-guide"><div class="big">{core.TYPE_ICONS[t]}</div><div><h3>{core.TYPE_LABELS[t]}</h3>'
            f'<p>{esc(what)}</p><div class="lab">The model looks for</div><ul>{"".join(f"<li>{esc(x)}</li>" for x in looks)}</ul>'
            f'<div class="lab">Good to know</div><p>{esc(note)}</p>'
            f'<div class="lab">From your cases · {count} event{"s" if count != 1 else ""}</div>{ex}'
            '<div class="note">Plain-English guide for this screen. The official definitions the model uses are '
            '<code>EVENT_TYPE_TAXONOMY</code> in <code>timeline_pipeline/schema.py</code>.</div></div></div>')


@st.dialog("Event types — what each one means", width="large")
def type_guide_dialog(start: str, samples: dict) -> None:
    t = st.pills("Type", core.EVENT_TYPES, default=start, format_func=lambda x: f"{core.TYPE_ICONS[x]} {core.TYPE_LABELS[x]}",
                 key=f"pl-guide-{start}", label_visibility="collapsed") or start
    st.html(guide_html(t, samples.get(t, []), len(samples.get(t, []))))


def type_guide_chips(samples: dict) -> None:
    st.html('<span class="pl-tag">Event types · tap one to learn</span>')
    with st.container(key="pl-typeguide", horizontal=True):
        for t in core.EVENT_TYPES:
            n = len(samples.get(t, []))
            if st.button(f"{core.TYPE_ICONS[t]} {core.TYPE_LABELS[t]} · {n}", key=f"pl-tg-{t}"):
                type_guide_dialog(t, samples)


# ---------------------------------------------------------------------------
# Building blocks
# ---------------------------------------------------------------------------
def rail(items: list[tuple[str, str]], state_key: str, back: bool) -> str:
    with st.container(key="pl-rail"):
        st.html('<div class="pl-ribbon"><span>◐</span>CLAIMS<br>TIMELINE</div>')
        history_arrows()
        current = st.session_state.setdefault(state_key, items[0][0])
        for name, icon in items:
            st.button(name, key=f"pl-nav-{name}", icon=icon, width="stretch",
                      type="secondary" if current == name else "tertiary",
                      on_click=st.session_state.__setitem__, args=(state_key, name))
        st.html("<div class='pl-railart'></div>")
        if back:
            st.button("All cases", key="pl-back", icon=":material/arrow_back:", width="stretch", on_click=core.go, args=("home",))
        look_menu()
    return current


def header(title: str, bubble: str | None, mail: tuple[str, str] = ("", "")) -> None:
    c1, c2, c3 = st.columns([3.4, 1, 1.5], vertical_alignment="center")
    with c1:
        st.html(f'<div class="pl-hello"><h1>{esc(title)}</h1></div>')
        if bubble is None:
            greeting_bubble()
        else:
            st.html(f'<span class="pl-bubble">{esc(bubble)}</span>')
    with c2:
        core.help_popover("Help")
    with c3:
        profile_chip(*mail)


def band(title: str, hand: str) -> str:
    return (f'<div class="pl-band"><div class="t"><b>{esc(title)}</b><span>{esc(hand)}</span></div>'
            '<div class="pl-art folder"></div><div class="pl-art code"></div><div class="pl-art mag"></div>'
            '<div class="pl-art spark" style="left:46%;top:26px"></div><div class="pl-art spark" style="right:31%;bottom:18px;transform:scale(.7)"></div></div>')


def month_grid(year: int, month: int, by_day: dict, selected: date | None, tip=None, day_href=None) -> str:
    """Month table. tip(day, events) → HTML shown on hover; day_href(day) → link for the day number."""
    cal = calendar.Calendar(firstweekday=6)
    head = "".join(f"<th>{d}</th>" for d in ["Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat"])
    weeks = cal.monthdatescalendar(year, month)
    rows = []
    for r, week in enumerate(weeks):
        cells = []
        for c, d in enumerate(week):
            evs = by_day.get(d, [])
            pos = ["up" if r >= len(weeks) / 2 else "", "l" if c <= 1 else "r" if c >= 5 else ""]
            cls = " ".join(x for x in ["out" if d.month != month else "", "sel" if d == selected else "", "has" if evs else ""] + pos if x)
            dots = "".join(f'<i style="--c:var(--t-{e.get("event_type", "other")})"></i>' for e in evs)
            lbl = (f'<span class="lbl">{esc(core.TYPE_LABELS.get(evs[0].get("event_type"), ""))}'
                   f'{" +" + str(len(evs) - 1) if len(evs) > 1 else ""}</span>') if evs and evs[0].get("summary") else ""
            num = str(d.day)
            if evs and day_href:
                num = f'<a href="{day_href(d)}" target="_self" title="Open this day">{d.day}</a>'
            tip_html = f'<div class="pl-tip">{tip(d, evs)}</div>' if evs and tip else ""
            cells.append(f'<td class="{cls}" tabindex="{0 if evs else -1}"><span class="n">{num}</span><div class="dots">{dots}</div>{lbl}{tip_html}</td>')
        rows.append("<tr>" + "".join(cells) + "</tr>")
    return f'<table class="pl-cal"><thead><tr>{head}</tr></thead><tbody>{"".join(rows)}</tbody></table>'


def event_tip(case_id: str, sources_by_id: dict, from_page: str):
    """Hover preview for a calendar day: type, summary, source, confidence + link to the source."""
    def tip(d: date, evs: list[dict]) -> str:
        out = [f'<div class="h">{d.strftime("%a, %b %d")} · {len(evs)} event{"s" if len(evs) != 1 else ""}</div>']
        for e in evs[:3]:
            t = e.get("event_type", "other")
            summ = e.get("summary", "")
            href = core.case_href(case_id, page="Evidence", src=e.get("source"), **{"from": f"case|{from_page}"})
            out.append(f'<div class="te"><b style="color:var(--t-{t})">{core.TYPE_ICONS.get(t, "")} {core.TYPE_LABELS.get(t, t)}</b>'
                       f'<span>{core.highlight_money(summ[:110] + ("…" if len(summ) > 110 else ""))}</span>'
                       f'<small>📄 {esc(core.source_name(e, sources_by_id))} · {core.pct(e.get("confidence"))} sure</small>'
                       f'<a href="{href}" target="_self">open source ↗</a></div>')
        if len(evs) > 3:
            out.append(f'<small>+ {len(evs) - 3} more — click the date</small>')
        return "".join(out)
    return tip


def cal_card(title: str, note: str, inner: str) -> str:
    return (f'<div style="position:relative"><div class="pl-spiral"></div><div class="pl-calcard">'
            f'<div class="pl-calhead"><h3>{esc(title)}</h3><span>{esc(note)}</span></div>{inner}</div></div>')


def day_card(e: dict, sources_by_id: dict) -> str:
    return (
        f'<div class="pl-ev {"" if e.get("event_date") else "undated"}"><div style="display:flex;gap:6px;flex-wrap:wrap">'
        f'{core.type_pill(e.get("event_type"))}{core.basis_badge(e)}{core.conf_badge(e)}</div>'
        f'<p>{core.highlight_money(e.get("summary", ""))}</p>'
        f'<div class="row"><i>🗓</i>{esc(core.format_date(e.get("event_date")) if e.get("event_date") else "No date in the documents")}</div>'
        f'<div class="row"><i>📄</i>{esc(core.source_name(e, sources_by_id))}</div>'
        + (f'<div class="row"><i>✎</i>Document written {esc(core.format_date(e.get("artifact_date")))}</div>' if e.get("artifact_date") else "")
        + f'{core.warnings_html(e)}{core.evidence_details_html(e, sources_by_id, "EVIDENCE")}</div>'
    )


def phone(cases: list[dict]) -> str:
    today = date.today()
    made = {core.parse_date(c["created_at"]) for c in cases}
    cells = "".join(f"<b>{d}</b>" for d in "SMTWTFS")
    for d in calendar.Calendar(firstweekday=6).itermonthdates(today.year, today.month):
        cls = " ".join(x for x in ["o" if d.month != today.month else "", "on" if d in made else "", "today" if d == today else ""] if x)
        cells += f'<span class="{cls}">{d.day}</span>'
    evs = "".join(f'<div class="ph-ev"><b>{esc(core.format_date(c["created_at"]))}</b>{esc(c["title"][:40])}</div>' for c in cases[:2])
    return (f'<div class="pl-phone"><div class="ph-h"><span>{today.strftime("%B %Y")}</span><span>☰</span></div>'
            f'<div class="pl-mini">{cells}</div>{evs or "<div class=ph-ev>No cases yet</div>"}</div>')


def meter(kind: str, p: float | None) -> str:
    v = max(0.0, min(1.0, p or 0.0))
    if kind == "ring":
        w = f'<div class="m-ring" style="--p:{v * 100:.0f}">{core.pct(p)}</div>'
    elif kind == "gauge":
        w = f'<div class="m-gauge" style="--p:{v * 100:.0f}"></div><span>{core.pct(p)}</span>'
    elif kind == "batt":
        w = f'<div class="m-batt" style="--p:{v * 100:.0f}"><i></i></div><span>{core.pct(p)}</span>'
    else:
        on = round(v * 10)
        w = '<div class="m-dots">' + "".join(f'<i class="{"on" if k < on else ""}"></i>' for k in range(10)) + f"</div><span>{core.pct(p)}</span>"
    return f'<div class="w">{w}</div>'


# ---------------------------------------------------------------------------
# Home
# ---------------------------------------------------------------------------
SHAPES = ["sh-folder", "sh-ticket", "sh-stack", "sh-folder sh-tilt-r", "sh-ticket", "sh-stack"]


def case_card(c: dict, k: int, s: dict) -> str:
    shape = SHAPES[k % len(SHAPES)]
    dark = "dark" if k % 2 else ""
    conf = s.get("conf") or 0
    meta = (f'{c["sources"]} documents · added {esc(core.format_date(c["created_at"]))}'
            f'{" · " + str(s["review"]) + " to review" if s.get("review") else ""}')
    href = core.case_href(c["case_id"], **{"from": "home|My cases"})
    n = c["events"] if c["events"] is not None else "–"
    status = f'{core.pct(s.get("conf"))} confident · open →' if c["events"] is not None else "not extracted yet · open →"
    if "sh-ticket" in shape:
        return (f'<a class="pl-course {shape} {dark}" href="{href}" target="_self"><div class="main"><b>{esc(c["title"])}</b><br><small>{meta}</small>'
                f'<div class="bar"><i style="width:{conf * 100:.0f}%"></i></div><div class="go">{status}</div></div>'
                f'<div class="stub"><div><span>{n}</span><small>EVENTS</small></div></div></a>')
    return (f'<a class="pl-course {shape} {dark}" data-tab="CASE {k + 1:02d}" href="{href}" target="_self">'
            f'<div class="top"><div><b>{esc(c["title"])}</b><br><small>{meta}</small></div><span class="pl-cnt">{n}</span></div>'
            f'<div class="bar"><i style="width:{conf * 100:.0f}%"></i></div><div class="go">{status}</div></a>')


def render_home() -> None:
    nav_col, main = st.columns([1, 4.6])
    with nav_col:
        page = rail([("My cases", ":material/folder_open:"), ("Calendar", ":material/calendar_month:"),
                     ("Developer", ":material/terminal:")], "pl-home-page", back=False)
    with main:
        first = (prof("pn") or "adjuster").split()[0]
        header(f"Hello, {first}.", None)
        cases = core.list_cases("Newest first")
        if cases is None:
            return
        summ = core.case_summaries(tuple(c["case_id"] for c in cases))
        if page == "Developer":
            core.render_real_case_panel("Add a real case from this computer")
            return
        if page == "Calendar":
            today = date.today()
            by_day: dict = {}
            for c in cases:
                d = core.parse_date(c["created_at"])
                if d:
                    by_day.setdefault(d, []).append({"event_type": "other", "summary": c["title"], "cid": c["case_id"], "n": c["events"]})
            months = sorted({(d.year, d.month) for d in by_day} | {(today.year, today.month)})
            ym = st.selectbox("Month", months, index=len(months) - 1, format_func=lambda m: f"{calendar.month_name[m[1]]} {m[0]}", key="pl-home-month")

            def tip(d, evs):
                return f'<div class="h">Added {d.strftime("%b %d")}</div>' + "".join(
                    f'<div class="te"><span>{esc(e["summary"])}</span><small>{e["n"] if e["n"] is not None else "no"} events extracted</small>'
                    f'<a href="{core.case_href(e["cid"], **{"from": "home|Calendar"})}" target="_self">open case ↗</a></div>' for e in evs)
            st.html(cal_card(f"{calendar.month_name[ym[1]]} {ym[0]}", "a mark = the day a case was added · hover to preview",
                             month_grid(ym[0], ym[1], by_day, today, tip=tip)))
            return

        samples: dict = {}
        for s in summ.values():
            for t, text in s.get("samples", []):
                samples.setdefault(t, []).append(text)
        total = sum(c["events"] or 0 for c in cases)
        st.html(band("My cases", f"{len(cases)} claim files · {total} events extracted"))
        type_guide_chips(samples)
        left, right = st.columns([1.6, 1])
        with left:
            c1, c2 = st.columns([2, 1.2], vertical_alignment="center")
            c1.html('<span class="pl-tag" style="margin-bottom:6px">Claim files</span>')
            with c2:
                if st.button("New case", type="primary", icon=":material/add:", width="stretch", help="Start a case — you can drop a .zip or a folder of documents"):
                    core.new_timeline_dialog()
            if not cases:
                st.html(core.empty_state("📘", "No cases yet", "Add a claim's documents and the model will build its timeline."))
            st.html("".join(case_card(c, k, summ.get(c["case_id"], {})) for k, c in enumerate(cases)))
            if cases:
                pick = st.selectbox("Manage", [c["case_id"] for c in cases],
                                    format_func=lambda cid: next(c["title"] for c in cases if c["case_id"] == cid), key="pl-manage")
                core.case_menu(next(c for c in cases if c["case_id"] == pick), "Rename or delete")
        with right:
            st.html(phone(cases))
            todo = [(c, summ[c["case_id"]]["review"]) for c in cases if summ.get(c["case_id"], {}).get("review")]
            with st.container(key="pl-todo"):
                st.html('<span class="pl-tag">To review</span>')
                if not todo:
                    st.caption("Nothing waiting — every extracted event looks solid.")
                for c, n in todo:
                    st.checkbox(f"check {n} event{'s' if n > 1 else ''} in {c['title']}", key=f"pl-todo-{c['case_id']}")
            top = max([1] + [c["events"] or 0 for c in cases])
            docs = sum(c["sources"] or 0 for c in cases)
            waiting = sum(n for _, n in todo)
            bars = "".join(f'<i style="height:{max(14, (c["events"] or 0) / top * 90):.0f}%"></i>' for c in cases[:6])
            st.html(f'<div class="pl-dark"><div class="pl-bars">{bars}</div><h4>Extraction so far</h4><div class="big">{total} events</div>'
                    f'<p>pulled from {docs} documents in {len(cases)} cases · {waiting} still to review</p></div>')


# ---------------------------------------------------------------------------
# Case
# ---------------------------------------------------------------------------
def render_case(case_id: str) -> None:
    view = core.load_view(case_id)
    if view is None:
        return
    sources_by_id = {s["artifact_id"]: s for s in view["sources"]}
    core.render_sources_sidebar(view)
    events = core.included_events(view)
    stats = core.case_stats(events, sources_by_id)

    nav_col, main = st.columns([1, 4.6])
    with nav_col:
        page = rail([("Overview", ":material/insights:"), ("Calendar", ":material/calendar_month:"),
                     ("Evidence", ":material/menu_book:"), ("Data", ":material/data_object:")], f"pl-page-{case_id}", back=True)
    with main:
        mail = (f"Claim timeline: {view['title']}", "\n".join(core.story_text(events)) if events else "")
        header(view["title"], f"{core.date_range_text(stats)} · {stats['count']} events · {len(view['sources'])} documents", mail)
        core.render_run_panel(view)
        core.status_banners(view)
        if not events and page != "Evidence":
            st.html(core.no_events_message(view, events))
            return
        if page == "Overview":
            overview(view, events, stats)
        elif page == "Calendar":
            calendar_page(case_id, events, sources_by_id)
        elif page == "Evidence":
            if view["sources"]:
                ids = [s["artifact_id"] for s in view["sources"]]
                if st.session_state.get(f"pl-reader-{case_id}") not in ids:
                    st.session_state.pop(f"pl-reader-{case_id}", None)
                sid = st.selectbox("Document", ids, format_func=lambda a: sources_by_id[a]["name"], key=f"pl-reader-{case_id}")
                st.html('<div class="pl-card sh-folder" data-tab="SOURCE READER" style="background:var(--paper)"><div class="pl-corner" style="background-image:var(--dd-mag)"></div>'
                        '<div class="sub">highlighted text = where the model found an event (hover for details)</div>'
                        + core.source_reader_html(sources_by_id[sid], events) + "</div>")
            c1, c2 = st.columns([4, 1.1])
            with c1:
                visible = core.filter_events(events, sources_by_id, case_id)
            with c2:
                core.export_menu(view, visible, sources_by_id)
            if visible:
                half = (len(visible) + 1) // 2
                a, b = st.columns(2)
                a.html('<div class="pl-ticketlist">' + "".join(day_card(e, sources_by_id) for e in visible[:half]) + "</div>")
                b.html('<div class="pl-ticketlist">' + "".join(day_card(e, sources_by_id) for e in visible[half:]) + "</div>")
            else:
                st.html(core.no_events_message(view, visible))
        else:
            data_page(view, events, sources_by_id)


def data_page(view, events, sources_by_id) -> None:
    cid = view["id"]
    c1, c2, c3 = st.columns([1.3, 1.4, 1], vertical_alignment="center")
    fmt = c1.segmented_control("Format", ["JSON", "JSONL"], default="JSON", key=f"pl-raw-{cid}", label_visibility="collapsed") or "JSON"
    pretty = c2.toggle("One field per line", value=False, key=f"pl-rawpretty-{cid}", disabled=fmt == "JSON",
                       help="JSONL keeps one event per line; turn this on to spread each event out.")
    with c3:
        core.export_menu(view, events, sources_by_id, "Download")
    text = json.dumps(events, indent=2) if fmt == "JSON" else "\n".join(json.dumps(e) for e in events)
    name = f"{cid}.{'json' if fmt == 'JSON' else 'jsonl'}"
    st.html(f'<div class="pl-monitor"><div class="bezel"><div class="screen"><div class="bar"><i></i><i></i><i></i><span>{esc(name)}</span>'
            f'<em>{len(events)} events · {len(text.encode()) / 1024:.1f} KB · wrapped, no sideways scroll</em></div>'
            f'<div class="scroll">{core.pretty_json_html(events, fmt, pretty)}</div></div></div><div class="neck"></div><div class="foot"></div></div>')


TYPE_SHAPES = ["sh-capsule", "sh-folder", "sh-ticket", "", "sh-capsule", "sh-ticket", "sh-folder", ""]


def overview(view, events, stats) -> None:
    left, right = st.columns([1.5, 1])
    total = max(1, stats["count"])
    cards = []
    for k, (t, n) in enumerate((t, n) for t, n in stats["by_type"].items() if n):
        shape = TYPE_SHAPES[k % len(TYPE_SHAPES)]
        cards.append(
            f'<div class="pl-type {shape} {"dark" if k % 2 else ""}" data-tab="{core.TYPE_LABELS[t].upper()}"><div class="ill">{core.TYPE_ICONS[t]}</div>'
            f'<div><b>{core.TYPE_LABELS[t]}</b><small>{n / total:.0%} of this case</small><div class="bar"><i style="width:{n / total * 100:.0f}%"></i></div></div>'
            f'<span class="pl-cnt">{n}</span></div>')
    with left:
        st.html(f'<div class="pl-card sh-stack"><div class="pl-corner" style="background-image:var(--dd-folder)"></div><h3>Event types</h3>'
                f'<div class="sub">what the model extracted · {esc(core.format_date(core.today_iso()))}</div><div class="pl-types">{"".join(cards)}</div></div>')
        samples: dict = {}
        for e in events:
            samples.setdefault(e.get("event_type", "other"), []).append(e.get("summary", ""))
        first = next((t for t, n in stats["by_type"].items() if n), "loss")
        if st.button("What do these types mean?", icon=":material/menu_book:", key=f"pl-types-help-{view['id']}", type="tertiary"):
            type_guide_dialog(first, samples)

    issues = [(k, e) for k, e in enumerate(events) if core.needs_review(e)]
    reviewed = sum(st.session_state.get(f"pl-chk-{view['id']}-{k}", False) for k, _ in issues)
    meters = [
        ("ring", "Dates stated", "written in the documents", stats["stated"]),
        ("gauge", "Evidence located", "excerpt found in its source", stats["located"]),
        ("batt", "Confidence", "average across events", stats["avg_conf"]),
        ("dots", "Reviewed", "issues ticked this visit", (reviewed / len(issues)) if issues else 1.0),
    ]
    right.html('<div class="pl-card sh-folder" data-tab="QUALITY" style="background:var(--paper)"><div class="pl-corner" style="background-image:var(--dd-mag);width:70px"></div>'
               '<h3>Evidence quality</h3><div class="sub">how solid this extracted timeline is</div>'
               + "".join(f'<div class="pl-meter"><div><b>{t}</b><small>{s}</small></div>{meter(kind, v)}</div>' for kind, t, s, v in meters) + "</div>")

    dated = sorted(core.parse_date(e["event_date"]) for e in events if e.get("event_date"))
    ribbon = ""
    if dated:
        span = max(1, (dated[-1] - dated[0]).days)
        ticks = "".join(f'<span class="tick" style="left:{(d - dated[0]).days / span * 100:.1f}%"></span>' for d in dated)
        ribbon = (f'<div class="pl-ribbonline"><span class="end" style="left:-11px"></span><span class="end" style="right:-11px"></span>{ticks}'
                  f'<small style="left:0">{dated[0].strftime("%b %d")}</small><small style="right:0">{dated[-1].strftime("%b %d")}</small></div>')
    right.html(f'<div class="pl-dark"><h4>Time span</h4><div class="big">{stats["days"]} days</div>'
               f'<p>{esc(core.date_range_text(stats))} · {stats["undated"]} undated</p>{ribbon}</div>')
    with right:
        with st.container(key="pl-todo-case"):
            st.html('<span class="pl-tag">To review</span>')
            if not issues:
                st.caption("Nothing to check — all clear.")
            for k, e in issues:
                st.checkbox(f"{core.short_date(e.get('event_date'))}: {', '.join(core.review_reasons(e))}",
                            key=f"pl-chk-{view['id']}-{k}", help=e.get("summary", ""))


def calendar_page(case_id, events, sources_by_id) -> None:
    by_day: dict = {}
    for e in events:
        d = core.parse_date(e.get("event_date"))
        if d:
            by_day.setdefault(d, []).append(e)
    undated = [e for e in events if not e.get("event_date")]
    days = sorted(by_day)
    if st.session_state.get(f"pl-day-{case_id}") not in days:
        st.session_state.pop(f"pl-day-{case_id}", None)
    left, right = st.columns([1.7, 1])
    with left:
        c1, c2 = st.columns([2, 1.6], vertical_alignment="bottom")
        mode = c1.segmented_control("View", ["Month", "Week", "Day"], default="Month", key=f"pl-mode-{case_id}",
                                    label_visibility="collapsed") or "Month"
        sel = c2.selectbox("Day", days, format_func=lambda d: d.strftime("%a, %b %d %Y"), key=f"pl-day-{case_id}",
                           label_visibility="collapsed") if days else None
        tip = event_tip(case_id, sources_by_id, "Calendar")

        def day_href(d: date) -> str:
            return core.case_href(case_id, page="Calendar", day=d.isoformat(), **{"from": "case|Calendar"})

        def ev_href(e: dict) -> str:
            return core.case_href(case_id, page="Evidence", src=e.get("source"), **{"from": "case|Calendar"})

        if not days:
            st.html(core.empty_state("🗓", "No dated events", "Everything in this case is undated."))
        elif mode == "Month":
            months = sorted({(d.year, d.month) for d in days})
            ym = (sel.year, sel.month) if sel else months[0]
            if len(months) > 1:
                ym = st.pills("Month", months, default=ym, format_func=lambda m: f"{calendar.month_abbr[m[1]]} {m[0]}",
                              key=f"pl-month-{case_id}") or ym
            st.html(cal_card(f"{calendar.month_name[ym[1]]} {ym[0]}", "hover a marked day to preview · click it to open",
                             month_grid(ym[0], ym[1], by_day, sel, tip=tip, day_href=day_href)))
        elif mode == "Week":
            start = sel - timedelta(days=(sel.weekday() + 1) % 7)
            notes = "".join(
                f'<div class="{"sel" if d == sel else ""}"><b>{d.strftime("%a %d")}</b>'
                + "".join(f'<a href="{ev_href(e)}" target="_self" title="{esc(e.get("summary", ""))} — open the source" '
                          f'style="--c:var(--t-{e.get("event_type", "other")})">{esc(e.get("summary", "")[:70])}</a>' for e in by_day.get(d, []))
                + "</div>" for d in (start + timedelta(days=k) for k in range(7)))
            st.html(f'<div class="pl-calhead" style="margin:.6rem 0"><h3 class="pl-hand" style="font-family:var(--hand);font-size:2.2rem;color:var(--accent);margin:0">'
                    f'Week of {start.strftime("%b %d")}</h3><span style="color:var(--muted);font-size:.8rem">one sticky note per day · click an event to see its source</span></div>'
                    f'<div class="pl-week">{notes}</div>')
        else:
            st.html(f'<div class="pl-calhead" style="margin:.6rem 0 .8rem"><h3 style="font-family:var(--hand);font-size:2.2rem;color:var(--accent);margin:0">'
                    f'{sel.strftime("%A, %B %d")}</h3><span style="color:var(--muted);font-size:.8rem">{len(by_day.get(sel, []))} events</span></div>'
                    + "".join(day_card(e, sources_by_id) for e in by_day.get(sel, [])))
    with right:
        st.html('<span class="pl-tag">Events</span><div style="height:1rem"></div>'
                + ("".join(day_card(e, sources_by_id) for e in by_day.get(sel, [])) if sel else "<p>No dated events.</p>"))
        if undated:
            st.html('<div style="height:.6rem"></div><span class="pl-tag">No date</span>'
                    '<p style="font-size:.9rem;color:var(--muted);margin:.4rem 0 .8rem">never guessed — these stay last</p>'
                    + "".join(day_card(e, sources_by_id) for e in undated))


core.page_setup(DESIGN)
init_profile()
apply_nav_extra()
track_history()
st.html(story_css())
st.html(doodle_css())
core.route(render_home, render_case)
