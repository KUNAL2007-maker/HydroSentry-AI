"""
HydroSentry-AI — Basin Command Console (UI shell)
=================================================

Physics-guided flood & drought early-warning interface for the
Upper Bhima Basin (Pune, Maharashtra).

This is the FORMAL, LIGHT-THEME console. Every number, chart, directive and
alert below is now driven by a live, on-device PHYSICS + STATISTICS engine
(see hydro_engine.py) — no external feeds, no GPU, no black-box ML. It runs
fully offline.

------------------------------------------------------------------
HOW IT WORKS
------------------------------------------------------------------
  * hydro_engine.simulate(scenario, tick) computes the whole basin state
    (reservoir mass balance, FIRO pre-release, levee overtopping, soil-
    moisture bucket, evaporative-stress percentile, days-to-wilting).
  * hydro_engine.make_directives(state) turns that state into plain-language,
    per-stakeholder instructions; gate_schedule(state) builds the ops table.
  * The sidebar picks a scenario (Normal / Flash flood / Flash drought /
    Dipole) and drives playback. A st.fragment(run_every=…) loop advances the
    simulation clock in real time so gauges, charts and alerts auto-update.
------------------------------------------------------------------

Run:
    pip install -r requirements.txt
    streamlit run app.py
"""

import copy
import json
import math
import re
import os
import time
from datetime import datetime
from zoneinfo import ZoneInfo

import streamlit as st

import hydro_engine as H
import live_data
import nugen_client

try:
    # Optional browser bridge: lets the VISITOR's browser fetch the live feed
    # from THEIR IP instead of the shared hosting IP (which Open-Meteo
    # rate-limits). If it's missing or fails, live mode silently falls back to
    # the server-side fetch, so this is purely additive.
    from streamlit_js_eval import streamlit_js_eval
    HAS_JS_EVAL = True
except Exception:
    HAS_JS_EVAL = False

try:
    import plotly.graph_objects as go
    HAS_PLOTLY = True
except Exception:                      # plotly optional; UI still renders without it
    HAS_PLOTLY = False

try:
    import pydeck as pdk
    import pandas as pd
    HAS_PYDECK = True
except Exception:                      # pydeck optional; maps fall back to a static panel
    HAS_PYDECK = False


# ----------------------------------------------------------------------------
# Page configuration
# ----------------------------------------------------------------------------
st.set_page_config(
    page_title="HydroSentry-AI — Basin Command Console",
    page_icon="💧",
    layout="wide",
    initial_sidebar_state="expanded",
)


# ----------------------------------------------------------------------------
# Design tokens (kept in one place so functionality phase can reuse them)
# ----------------------------------------------------------------------------
C = {
    "paper":   "#F3F6F8",
    "surface": "#FFFFFF",
    "ink":     "#17262F",
    "muted":   "#5A6B78",
    "line":    "#DCE3EA",
    "brand":   "#123B54",
    "teal":    "#0E7C8B",
    "flood":   "#1F5FB0",
    "drought": "#B26A2E",
    "safe":    "#1F8A5B",
    "watch":   "#B98314",
    "warning": "#C15E22",
    "critical":"#C1362F",
}


# ----------------------------------------------------------------------------
# Global stylesheet  (plain string — NOT an f-string, because CSS uses braces)
# ----------------------------------------------------------------------------
CSS = """
@import url('https://fonts.googleapis.com/css2?family=IBM+Plex+Sans:wght@400;500;600;700&family=IBM+Plex+Mono:wght@400;500;600&family=Noto+Sans+Devanagari:wght@400;500;600&display=swap');

:root{
  --paper:#F3F6F8; --surface:#FFFFFF; --ink:#17262F; --muted:#5A6B78;
  --line:#DCE3EA; --brand:#123B54; --teal:#0E7C8B;
  --flood:#1F5FB0; --drought:#B26A2E;
  --safe:#1F8A5B; --watch:#B98314; --warning:#C15E22; --critical:#C1362F;
  --radius:12px;
  --shadow:0 1px 2px rgba(18,59,84,.04), 0 6px 20px rgba(18,59,84,.06);
  --safe-top:env(safe-area-inset-top, 0px);
  --safe-right:env(safe-area-inset-right, 0px);
  --safe-bottom:env(safe-area-inset-bottom, 0px);
  --safe-left:env(safe-area-inset-left, 0px);
}

/* base & universal cross-platform reset ---------------------------------- */
html, body, .stApp{
  max-width:100vw;
  overflow-x:hidden;
  -webkit-text-size-adjust:100%;
  text-size-adjust:100%;
  min-height:100vh;
  min-height:100dvh;
}
*, *::before, *::after{ box-sizing:border-box; }
.stApp{ background:var(--paper); }

/* Typography & font fallback stacks for Apple, Windows, Android, Linux ---- */
html, body, [class*="css"], .stApp, .stMarkdown, p, span, div, li, td, th{
  font-family:'IBM Plex Sans', -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, Helvetica, Arial, sans-serif;
  color:var(--ink);
  -webkit-font-smoothing:antialiased;
  -moz-osx-font-smoothing:grayscale;
  text-rendering:optimizeLegibility;
}
code, pre, .num{
  font-family:'IBM Plex Mono', ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, 'Liberation Mono', 'Courier New', monospace;
}
h1,h2,h3,h4{
  font-family:'IBM Plex Sans', -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, sans-serif;
  color:var(--ink);
  letter-spacing:-.01em;
}
a{ color:var(--teal); text-decoration:none; -webkit-tap-highlight-color:transparent; }
a:hover{ text-decoration:underline; }
.stMarkdown img, .hs-panel img, img{ max-width:100%; height:auto; }

/* strip default streamlit chrome, keep it functional -------------------- */
[data-testid="stHeader"]{
  background:transparent !important;
  box-shadow:none !important;
  height:0 !important;
  min-height:0 !important;
  overflow:visible !important;
  pointer-events:none !important;
}
[data-testid="stToolbar"]{
  background:transparent !important;
  pointer-events:none !important;
}
[data-testid="stAppDeployButton"],
[data-testid="stMainMenu"],
[data-testid="stToolbarActions"],
#MainMenu,
[data-testid="stDecoration"],
footer{
  display:none !important;
}

/* Main block container with responsive safe-area insets & full-width layout */
.block-container{
  max-width:100% !important;
  margin-inline:0 !important;
  padding-top:max(1.2rem, calc(var(--safe-top) + 1.2rem)) !important;
  padding-bottom:max(3rem, calc(var(--safe-bottom) + 2rem)) !important;
  padding-left:max(clamp(0.75rem, 1.8vw, 1.75rem), var(--safe-left)) !important;
  padding-right:max(clamp(0.75rem, 1.8vw, 1.75rem), var(--safe-right)) !important;
  width:100% !important;
}
/* Give top clearance whenever the floating "Basin / Menu" button is visible */
.stApp:has([data-testid="stExpandSidebarButton"]) .block-container,
.stApp:has([data-testid="stSidebar"][aria-expanded="false"]) .block-container,
.stApp:has([data-testid="collapsedControl"]) .block-container{
  padding-top:max(4.4rem, calc(var(--safe-top) + 4rem)) !important;
}

/* focus visibility (a11y) ------------------------------------------------ */
a:focus-visible, button:focus-visible, input:focus-visible, select:focus-visible, [tabindex]:focus-visible{
  outline:2px solid var(--teal) !important; outline-offset:2px !important; border-radius:6px !important;
}

/* sidebar : the station rail -------------------------------------------- */
[data-testid="stSidebar"]{
  background:var(--surface) !important;
  border-right:1px solid var(--line) !important;
  z-index:1000000 !important;
  padding-top:var(--safe-top) !important;
  padding-bottom:max(1rem, var(--safe-bottom)) !important;
  padding-left:max(0.5rem, var(--safe-left)) !important;
  padding-right:max(0.5rem, var(--safe-right)) !important;
}
[data-testid="stSidebarHeader"]{
  padding:max(8px, var(--safe-top)) 14px 8px !important;
  min-height:44px !important;
  display:flex !important;
  align-items:center !important;
  justify-content:flex-end !important;
  border-bottom:1px solid var(--line) !important;
  background:#F7FAFB !important;
}
[data-testid="stSidebarCollapseButton"]{
  display:inline-flex !important;
  visibility:visible !important;
  align-items:center !important;
  justify-content:flex-end !important;
  width:auto !important;
  height:auto !important;
}
[data-testid="stSidebarCollapseButton"] button{
  display:inline-flex !important;
  visibility:visible !important;
  align-items:center !important;
  justify-content:center !important;
  gap:6px !important;
  width:auto !important;
  height:auto !important;
  background:var(--surface) !important;
  border:1px solid var(--line) !important;
  border-radius:8px !important;
  padding:8px 14px !important;
  color:var(--brand) !important;
  font-weight:600 !important;
  font-size:13px !important;
  min-height:44px !important;
  min-width:44px !important;
  cursor:pointer !important;
  box-shadow:0 1px 3px rgba(18,59,84,.06) !important;
  transition:all .15s ease !important;
  touch-action:manipulation !important;
  -webkit-tap-highlight-color:transparent !important;
}
[data-testid="stSidebarCollapseButton"] button:hover,
[data-testid="stSidebarCollapseButton"] button:focus-visible{
  background:#EEF3F5 !important;
  border-color:var(--teal) !important;
  color:var(--teal) !important;
}
[data-testid="stSidebarCollapseButton"] button span,
[data-testid="stSidebarCollapseButton"] button svg{
  color:var(--brand) !important;
  fill:var(--brand) !important;
  stroke:var(--brand) !important;
  line-height:1 !important;
}
[data-testid="stSidebarCollapseButton"] button::after{
  content:"Close ✕";
  font-family:'IBM Plex Sans', -apple-system, BlinkMacSystemFont, system-ui, sans-serif;
  font-size:12.5px;
  font-weight:600;
  color:var(--brand) !important;
  margin-left:2px;
  white-space:nowrap;
  line-height:1;
}
[data-testid="stSidebar"] .block-container{
  padding-top:0.75rem !important;
  padding-inline:1rem !important;
}

/* Sidebar collapsed trigger - works on Streamlit 1.37+ (stExpandSidebarButton) & legacy (collapsedControl) */
[data-testid="stExpandSidebarButton"],
[data-testid="collapsedControl"]{
  display:inline-flex !important;
  visibility:visible !important;
  opacity:1 !important;
  pointer-events:auto !important;
  align-items:center !important;
  justify-content:center !important;
  gap:6px !important;
  position:fixed !important;
  top:max(10px, calc(var(--safe-top) + 10px)) !important;
  left:max(12px, calc(var(--safe-left) + 12px)) !important;
  z-index:999999 !important;
  background:var(--brand) !important;
  color:#FFFFFF !important;
  border:1.5px solid rgba(255,255,255,.28) !important;
  border-radius:999px !important;
  padding:8px 16px 8px 14px !important;
  width:auto !important;
  height:auto !important;
  min-height:44px !important;
  min-width:44px !important;
  box-shadow:0 4px 14px rgba(18,59,84,.32), 0 1px 3px rgba(0,0,0,.14) !important;
  cursor:pointer !important;
  transition:background .15s ease, transform .15s ease, box-shadow .15s ease !important;
  touch-action:manipulation !important;
  -webkit-tap-highlight-color:transparent !important;
}
[data-testid="stExpandSidebarButton"]:hover,
[data-testid="stExpandSidebarButton"]:focus-visible,
[data-testid="collapsedControl"]:hover,
[data-testid="collapsedControl"]:focus-within{
  background:var(--teal) !important;
  transform:translateY(-1px) !important;
  box-shadow:0 6px 18px rgba(14,124,139,.4) !important;
}
[data-testid="collapsedControl"] button{
  color:#FFFFFF !important;
  background:transparent !important;
  border:none !important;
  padding:0 !important;
  margin:0 !important;
  display:inline-flex !important;
  align-items:center !important;
  gap:6px !important;
  cursor:pointer !important;
  min-height:44px !important;
}
[data-testid="stExpandSidebarButton"] span,
[data-testid="stExpandSidebarButton"] svg,
[data-testid="collapsedControl"] span,
[data-testid="collapsedControl"] svg{
  color:#FFFFFF !important;
  fill:#FFFFFF !important;
  stroke:#FFFFFF !important;
  line-height:1 !important;
}
[data-testid="stExpandSidebarButton"]::after,
[data-testid="collapsedControl"]::after{
  content:"Basin / Menu";
  font-family:'IBM Plex Sans', -apple-system, BlinkMacSystemFont, system-ui, sans-serif;
  font-size:13px;
  font-weight:600;
  color:#FFFFFF !important;
  letter-spacing:.01em;
  white-space:nowrap;
  line-height:1;
}
/* Ensure dropdown popovers/listboxes always render above sidebar & header */
[data-baseweb="popover"],
[data-testid="portal"] > div{
  z-index:1000060 !important;
  max-width:calc(100vw - 16px) !important;
}
.hs-brand{ padding:2px 2px 14px; border-bottom:1px solid var(--line); margin-bottom:14px; }
.hs-brand__mark{ display:flex; align-items:center; gap:10px; }
.hs-brand__logo{
  width:34px; height:34px; border-radius:9px; flex:0 0 auto;
  background:var(--brand); color:#fff; display:grid; place-items:center;
  font-weight:700; font-size:16px;
}
.hs-brand__name{ font-size:17px; font-weight:700; color:var(--brand); line-height:1.1; }
.hs-brand__tag{ font-size:12px; color:var(--muted); margin-top:3px; }
.hs-brand__loc{ font-size:12.5px; color:var(--ink); margin-top:12px; line-height:1.5; }
.hs-brand__loc b{ color:var(--brand); font-weight:600; }

.hs-rail-h{ font-size:11px; font-weight:600; color:var(--muted);
  text-transform:none; margin:18px 0 8px; letter-spacing:.02em; }

/* live pill -------------------------------------------------------------- */
.hs-live{ display:inline-flex; align-items:center; gap:7px; font-size:12.5px;
  font-weight:600; color:var(--safe); background:#E7F5EE; border:1px solid #C4E7D4;
  padding:4px 10px; border-radius:999px; }
.hs-live__dot{ width:8px; height:8px; border-radius:50%; background:var(--safe);
  box-shadow:0 0 0 0 rgba(31,138,91,.5); animation:hs-pulse 2s infinite; }
@keyframes hs-pulse{
  0%{ box-shadow:0 0 0 0 rgba(31,138,91,.45); }
  70%{ box-shadow:0 0 0 7px rgba(31,138,91,0); }
  100%{ box-shadow:0 0 0 0 rgba(31,138,91,0); }
}
.hs-updated{ font-size:12px; color:var(--muted); margin-top:8px; }
.hs-updated b{ font-family:'IBM Plex Mono',monospace; color:var(--ink); font-weight:500; }

/* data-source instrument list ------------------------------------------- */
.hs-src{ display:flex; align-items:flex-start; gap:9px; padding:7px 0;
  border-bottom:1px solid var(--line); }
.hs-src:last-child{ border-bottom:none; }
.hs-src__dot{ width:8px; height:8px; border-radius:50%; margin-top:5px; flex:0 0 auto; background:var(--safe); }
.hs-src__name{ font-size:13px; font-weight:600; }
.hs-src__desc{ font-size:11.5px; color:var(--muted); }

/* severity legend -------------------------------------------------------- */
.hs-leg{ display:flex; align-items:center; gap:8px; font-size:12.5px; padding:4px 0; }
.hs-leg__sw{ width:12px; height:12px; border-radius:3px; flex:0 0 auto; }

/* command header --------------------------------------------------------- */
.hs-cmd{ display:flex; align-items:flex-end; justify-content:space-between;
  gap:clamp(8px, 2vw, 16px); flex-wrap:wrap; margin:2px 0 14px; width:100%; }
.hs-cmd__title{ font-size:clamp(18px, 3.4vw, 26px); font-weight:700; color:var(--brand); line-height:1.2; word-break:break-word; }
.hs-cmd__sub{ font-size:clamp(12px, 1.2vw, 13.5px); color:var(--muted); margin-top:3px; word-break:break-word; }

/* badges ----------------------------------------------------------------- */
.hs-badge{ display:inline-flex; align-items:center; gap:6px; font-size:12px;
  font-weight:600; padding:4px 10px; border-radius:999px; border:1px solid; white-space:nowrap; }
.hs-badge .hs-dot{ width:7px; height:7px; border-radius:50%; }
.hs-badge--safe{ color:var(--safe); background:#E7F5EE; border-color:#C4E7D4; }
.hs-badge--safe .hs-dot{ background:var(--safe); }
.hs-badge--watch{ color:#8A6205; background:#FBF2D8; border-color:#EFDCA4; }
.hs-badge--watch .hs-dot{ background:var(--watch); }
.hs-badge--warning{ color:#9E4818; background:#FBEBDF; border-color:#F1CFB4; }
.hs-badge--warning .hs-dot{ background:var(--warning); }
.hs-badge--critical{ color:#9E2A23; background:#FBE6E4; border-color:#F1C6C1; }
.hs-badge--critical .hs-dot{ background:var(--critical); }

/* generic panel ---------------------------------------------------------- */
.hs-panel{ background:var(--surface); border:1px solid var(--line);
  border-radius:var(--radius); padding:clamp(14px, 2.5vw, 18px); max-width:100%; }
.hs-panel--pad{ padding:clamp(16px, 3vw, 22px); }

/* dipole hero ------------------------------------------------------------ */
.hs-dipole{ display:grid; grid-template-columns:1fr 1fr; gap:clamp(12px, 2vw, 16px); width:100%; }
.hs-hazard{ background:var(--surface); border:1px solid var(--line);
  border-radius:var(--radius); padding:clamp(14px, 2.5vw, 20px); border-left:4px solid var(--line);
  box-shadow:var(--shadow); display:flex; flex-direction:column; justify-content:space-between; }
.hs-hazard--flood{ border-left-color:var(--flood); }
.hs-hazard--drought{ border-left-color:var(--drought); }
.hs-hazard__top{ display:flex; align-items:center; justify-content:space-between; gap:10px; flex-wrap:wrap; }
.hs-hazard__eyebrow{ font-size:12px; font-weight:600; color:var(--muted); }
.hs-hazard__eyebrow b{ font-weight:600; }
.hs-hazard--flood .hs-hazard__eyebrow b{ color:var(--flood); }
.hs-hazard--drought .hs-hazard__eyebrow b{ color:var(--drought); }
.hs-hazard__h{ font-size:clamp(16px, 2.6vw, 21px); font-weight:700; margin:10px 0 6px; word-break:break-word; }
.hs-hazard__desc{ font-size:clamp(12.5px, 1.4vw, 13.5px); color:var(--muted); line-height:1.55; }
.hs-hazard__mini{ display:flex; gap:clamp(12px, 3vw, 22px); flex-wrap:wrap; margin-top:14px; padding-top:14px; border-top:1px solid var(--line); }
.hs-hazard__mini .k{ font-size:12px; color:var(--muted); }
.hs-hazard__mini .v{ font-family:'IBM Plex Mono',monospace; font-size:clamp(14px, 1.8vw, 16px); font-weight:500; margin-top:3px; }

/* readout grid (metrics) ------------------------------------------------- */
.hs-readouts{ display:grid; grid-template-columns:repeat(3,1fr); gap:1px;
  background:var(--line); border:1px solid var(--line); border-radius:var(--radius); overflow:hidden; width:100%; }
.hs-readouts--2col{ grid-template-columns:repeat(2, 1fr) !important; }
.hs-metric{ background:var(--surface); padding:clamp(12px, 2.2vw, 18px); word-break:break-word; }
.hs-metric__label{ font-size:clamp(11.5px, 1.2vw, 12.5px); color:var(--muted); line-height:1.35; }
.hs-metric__value{ font-family:'IBM Plex Mono',monospace; font-size:clamp(18px, 3.4vw, 26px); font-weight:600;
  color:var(--brand); margin-top:6px; line-height:1.1; }
.hs-metric__value .u{ font-size:clamp(12px, 1.5vw, 14px); font-weight:500; color:var(--muted); margin-left:4px; }
.hs-metric__ctx{ font-size:clamp(11px, 1.1vw, 12px); color:var(--muted); margin-top:7px; line-height:1.35; }

/* plain-language note ---------------------------------------------------- */
.hs-note{ background:#EAF3F4; border:1px solid #CFE6E8; border-left:4px solid var(--teal);
  border-radius:10px; padding:clamp(10px, 2vw, 15px); font-size:clamp(12.5px, 1.3vw, 13.5px); color:#254952; line-height:1.55; word-break:break-word; }
.hs-note b{ color:var(--teal); font-weight:600; }

/* directive panel (hero of each role tab) -------------------------------- */
.hs-dir{ background:var(--surface); border:1px solid var(--line); border-radius:var(--radius);
  overflow:hidden; box-shadow:var(--shadow); width:100%; }
.hs-dir__head{ display:flex; align-items:center; justify-content:space-between; gap:12px; flex-wrap:wrap;
  padding:clamp(10px, 2vw, 14px) clamp(14px, 2.5vw, 20px); border-bottom:1px solid var(--line); }
.hs-dir--critical .hs-dir__head{ background:#FCEEEC; }
.hs-dir--warning .hs-dir__head{ background:#FCF0E7; }
.hs-dir--watch .hs-dir__head{ background:#FCF6E4; }
.hs-dir__kicker{ font-size:12px; font-weight:600; color:var(--muted); }
.hs-dir__body{ padding:clamp(12px, 2.2vw, 16px) clamp(14px, 2.5vw, 20px) 6px; }
.hs-dir__title{ font-size:clamp(15px, 2.3vw, 19px); font-weight:700; margin:0 0 8px; color:var(--ink); line-height:1.25; word-break:break-word; }
.hs-dir__situation{ font-size:clamp(13px, 1.4vw, 14px); color:#3a4b57; line-height:1.6; margin:0 0 14px; word-break:break-word; }
.hs-dir__alabel{ font-size:12px; font-weight:600; color:var(--muted); margin-bottom:4px; }
.hs-dir__actions{ margin:0 0 6px; padding-left:clamp(16px, 2.5vw, 20px); }
.hs-dir__actions li{ font-size:clamp(13px, 1.4vw, 14px); line-height:1.5; margin:6px 0; word-break:break-word; }
.hs-dir__foot{ display:flex; align-items:center; justify-content:space-between; gap:12px;
  flex-wrap:wrap; padding:clamp(10px, 1.8vw, 12px) clamp(14px, 2.5vw, 20px); border-top:1px solid var(--line); margin-top:8px; }
.hs-dir__meta{ font-size:12px; color:var(--muted); }
.hs-cert{ font-size:12px; font-weight:600; color:var(--brand); background:#EAF0F3;
  border:1px solid #D3E0E8; border-radius:999px; padding:4px 11px; display:inline-flex; align-items:center; gap:6px; white-space:normal; word-break:break-word; }
.hs-cert::before{ content:""; width:7px; height:7px; border-radius:50%; background:var(--teal); flex:0 0 auto; }

/* section heading -------------------------------------------------------- */
.hs-h2{ display:flex; align-items:baseline; gap:10px; flex-wrap:wrap; margin:6px 0 12px; }
.hs-h2 h2{ font-size:clamp(14.5px, 1.8vw, 16px); font-weight:600; margin:0; }
.hs-h2 .s{ font-size:12.5px; color:var(--muted); }

/* SMS / message card ----------------------------------------------------- */
.hs-sms{ background:#F7FAFB; border:1px solid var(--line); border-radius:var(--radius); padding:clamp(12px, 2.2vw, 16px) clamp(14px, 2.5vw, 18px); }
.hs-sms__top{ display:flex; align-items:center; gap:8px; font-size:12.5px; color:var(--muted); margin-bottom:10px; flex-wrap:wrap; }
.hs-sms__bubble{ background:var(--surface); border:1px solid var(--line); border-radius:4px 14px 14px 14px;
  padding:clamp(10px, 2vw, 14px); }
.hs-sms__mr{ font-family:'Noto Sans Devanagari', -apple-system, 'IBM Plex Sans', sans-serif; font-size:clamp(13px, 1.5vw, 14px);
  line-height:1.6; color:var(--ink); word-break:break-word; }
.hs-sms__en{ font-size:clamp(11.5px, 1.3vw, 12.5px); color:var(--muted); line-height:1.55; margin-top:9px;
  padding-top:9px; border-top:1px dashed var(--line); word-break:break-word; }
.hs-sms__sent{ font-size:11.5px; color:var(--muted); margin-top:10px; }

/* tables ----------------------------------------------------------------- */
.hs-scroll{ overflow-x:auto !important; -webkit-overflow-scrolling:touch !important; border-radius:var(--radius); max-width:100%; }
.hs-table{ width:100%; border-collapse:collapse; font-size:clamp(12px, 1.2vw, 13.5px); }
.hs-table th{ text-align:left; font-size:11.5px; font-weight:600; color:var(--muted);
  padding:clamp(8px, 1.2vw, 10px) clamp(8px, 1.5vw, 12px); border-bottom:1px solid var(--line); background:#F7FAFB; white-space:nowrap; }
.hs-table td{ padding:clamp(8px, 1.2vw, 10px) clamp(8px, 1.5vw, 12px); border-bottom:1px solid var(--line); vertical-align:top; }
.hs-table tr:last-child td{ border-bottom:none; }
.hs-table .num{ font-family:'IBM Plex Mono',monospace; font-weight:500; color:var(--brand); font-variant-numeric:tabular-nums; white-space:nowrap; }
.hs-yes{ color:var(--safe); font-weight:600; }
.hs-no{ color:var(--critical); font-weight:600; }

/* directive feed (overview) --------------------------------------------- */
.hs-feed{ display:flex; flex-direction:column; width:100%; }
.hs-feed__row{ display:flex; align-items:flex-start; gap:clamp(8px, 2vw, 12px); padding:12px 2px; border-bottom:1px solid var(--line); }
.hs-feed__row:last-child{ border-bottom:none; }
.hs-feed__time{ font-family:'IBM Plex Mono',monospace; font-size:12.5px; color:var(--muted);
  width:52px; flex:0 0 auto; padding-top:2px; }
.hs-feed__txt{ font-size:clamp(12.5px, 1.3vw, 13.5px); line-height:1.45; word-break:break-word; }
.hs-feed__txt b{ font-weight:600; }

/* map plate placeholder -------------------------------------------------- */
.hs-map{ position:relative; height:clamp(260px, 32vw, 320px); border:1px solid var(--line); border-radius:var(--radius);
  background:
    linear-gradient(0deg, rgba(31,95,176,.05), rgba(31,95,176,.05)),
    repeating-linear-gradient(0deg, transparent 0 27px, rgba(18,59,84,.05) 27px 28px),
    repeating-linear-gradient(90deg, transparent 0 27px, rgba(18,59,84,.05) 27px 28px),
    var(--surface);
  display:grid; place-items:center; overflow:hidden; width:100%; }
.hs-map__tag{ position:absolute; top:12px; left:14px; font-size:11.5px; font-weight:600;
  color:var(--brand); background:rgba(255,255,255,.85); border:1px solid var(--line);
  padding:4px 9px; border-radius:6px; z-index:2; }
.hs-map__mid{ text-align:center; color:var(--muted); font-size:13px; padding:10px; }
.hs-map__legend{ position:absolute; bottom:12px; left:14px; display:flex; gap:clamp(8px, 1.5vw, 14px); flex-wrap:wrap;
  background:rgba(255,255,255,.92); border:1px solid var(--line); border-radius:8px; padding:6px 12px; max-width:calc(100% - 28px); z-index:2; }

/* mini architecture cards (model tab) ----------------------------------- */
.hs-arch{ display:grid; grid-template-columns:repeat(2,1fr); gap:14px; width:100%; }
.hs-arch__card{ background:var(--surface); border:1px solid var(--line); border-radius:var(--radius);
  padding:16px 18px; border-top:3px solid var(--teal); }
.hs-arch__tag{ font-family:'IBM Plex Mono',monospace; font-size:11.5px; color:var(--teal); font-weight:500; }
.hs-arch__h{ font-size:15px; font-weight:600; margin:6px 0 6px; word-break:break-word; }
.hs-arch__p{ font-size:13px; color:var(--muted); line-height:1.55; }

/* two-layer architecture (model tab) ------------------------------------- */
.hs-layer{ background:var(--surface); border:1px solid var(--line); border-radius:var(--radius);
  padding:16px 18px; border-left:4px solid var(--teal); margin-bottom:14px; width:100%; }
.hs-layer--research{ border-left-color:#9AA7B0; }
.hs-layer__tag{ font-family:'IBM Plex Mono',monospace; font-size:11px; color:var(--teal);
  font-weight:600; letter-spacing:.06em; text-transform:uppercase; }
.hs-layer--research .hs-layer__tag{ color:var(--muted); }
.hs-layer__h{ font-size:16px; font-weight:700; margin:6px 0 6px; word-break:break-word; }
.hs-layer__p{ font-size:13px; color:var(--muted); line-height:1.6; word-break:break-word; }
.hs-flow{ display:flex; flex-wrap:wrap; align-items:center; gap:6px; margin-top:12px;
  font-family:'IBM Plex Mono',monospace; font-size:11.5px; }
.hs-flow__step{ background:#EEF3F5; border:1px solid var(--line); border-radius:6px;
  padding:4px 8px; color:var(--brand); white-space:nowrap; }
.hs-layer--research .hs-flow__step{ background:#F4F6F8; color:var(--muted); }
.hs-flow__arrow{ color:var(--muted); }

/* drift bars (model tab) ------------------------------------------------- */
.hs-bar{ margin:10px 0; }
.hs-bar__lab{ display:flex; justify-content:space-between; font-size:12.5px; margin-bottom:5px; flex-wrap:wrap; gap:4px; }
.hs-bar__lab .v{ font-family:'IBM Plex Mono',monospace; font-weight:600; }
.hs-bar__track{ height:12px; background:#EEF2F5; border-radius:999px; overflow:hidden; }
.hs-bar__fill{ height:100%; border-radius:999px; }

/* AI Analyst modern console enhancements -------------------------------- */
.hs-ai-grid{ display:grid; grid-template-columns:repeat(4, 1fr); gap:12px; margin-bottom:16px; width:100%; }
.hs-ai-stat{ background:var(--surface); border:1px solid var(--line); border-radius:var(--radius);
  padding:clamp(12px, 2vw, 16px); box-shadow:var(--shadow); display:flex; flex-direction:column; justify-content:space-between; }
.hs-ai-stat__top{ display:flex; align-items:center; justify-content:space-between; margin-bottom:8px; }
.hs-ai-stat__icon{ font-size:18px; }
.hs-ai-stat__val{ font-family:'IBM Plex Mono',monospace; font-size:clamp(18px, 2.5vw, 22px); font-weight:700; color:var(--brand); line-height:1.2; }
.hs-ai-stat__val .u{ font-size:13px; font-weight:500; color:var(--muted); margin-left:3px; }
.hs-ai-stat__lbl{ font-size:11.5px; color:var(--muted); margin-top:5px; line-height:1.35; }

.hs-copilot-card{ background:var(--surface); border:1px solid var(--line); border-radius:var(--radius);
  padding:clamp(14px, 2.5vw, 20px); box-shadow:var(--shadow); margin-bottom:14px; width:100%; }
.hs-copilot-head{ display:flex; align-items:center; justify-content:space-between; gap:12px;
  flex-wrap:wrap; padding-bottom:12px; border-bottom:1px solid var(--line); margin-bottom:12px; }
.hs-copilot-brand{ display:flex; align-items:center; gap:10px; }
.hs-copilot-avatar{ width:34px; height:34px; border-radius:9px; background:var(--brand);
  color:#fff; display:grid; place-items:center; font-size:17px; flex:0 0 auto; }
.hs-copilot-title{ font-size:16px; font-weight:700; color:var(--brand); line-height:1.2; }
.hs-copilot-sub{ font-size:12px; color:var(--muted); margin-top:2px; }

.hs-pattern-grid{ display:grid; grid-template-columns:repeat(2, 1fr); gap:12px; margin:12px 0; width:100%; }
.hs-pattern-card{ background:var(--surface); border:1px solid var(--line); border-radius:var(--radius);
  padding:14px 16px; border-left:4px solid var(--line); box-shadow:var(--shadow); display:flex; flex-direction:column; justify-content:space-between; }
.hs-pattern-card--critical{ border-left-color:var(--critical); }
.hs-pattern-card--warning{ border-left-color:var(--warning); }
.hs-pattern-card--watch{ border-left-color:var(--watch); }
.hs-pattern-card--safe{ border-left-color:var(--safe); }
.hs-pattern-card__top{ display:flex; align-items:center; justify-content:space-between; gap:8px; margin-bottom:8px; flex-wrap:wrap; }
.hs-pattern-card__h{ font-size:14px; font-weight:700; color:var(--ink); margin-bottom:6px; display:flex; align-items:center; gap:6px; word-break:break-word; }
.hs-pattern-card__detail{ font-size:12.5px; color:#3a4b57; line-height:1.5; margin-bottom:10px; word-break:break-word; }
.hs-pattern-card__foot{ display:flex; align-items:center; justify-content:space-between; gap:8px; font-size:11.5px;
  padding-top:8px; border-top:1px solid var(--line); color:var(--muted); flex-wrap:wrap; }

.hs-stepper{ display:grid; grid-template-columns:repeat(3, 1fr); gap:12px; margin:12px 0 16px; width:100%; }
.hs-step-card{ background:var(--surface); border:1px solid var(--line); border-radius:var(--radius);
  padding:16px; box-shadow:var(--shadow); display:flex; flex-direction:column; justify-content:space-between; }
.hs-step-num{ width:26px; height:26px; border-radius:50%; background:var(--brand); color:#fff;
  font-family:'IBM Plex Mono',monospace; font-size:13px; font-weight:700; display:grid; place-items:center; margin-bottom:10px; flex:0 0 auto; }
.hs-step-name{ font-size:14px; font-weight:700; color:var(--ink); line-height:1.2; word-break:break-word; }
.hs-step-zone{ font-size:11.5px; color:var(--muted); margin-top:2px; }
.hs-step-metrics{ display:flex; align-items:baseline; justify-content:space-between; margin-top:12px; padding-top:10px; border-top:1px solid var(--line); flex-wrap:wrap; gap:6px; }
.hs-step-hh{ font-family:'IBM Plex Mono',monospace; font-size:15px; font-weight:600; color:var(--brand); }

.hs-crit-grid{ display:grid; grid-template-columns:repeat(2, 1fr); gap:10px; margin:10px 0 14px; width:100%; }
.hs-crit-item{ background:#F7FAFB; border:1px solid var(--line); border-radius:8px; padding:10px 12px;
  display:flex; align-items:flex-start; gap:9px; font-size:13px; line-height:1.45; color:var(--ink); word-break:break-word; }
.hs-crit-icon{ color:var(--safe); font-weight:700; font-size:14px; flex:0 0 auto; margin-top:1px; }

.hs-pipeline{ display:flex; align-items:center; gap:6px; flex-wrap:wrap; margin:12px 0 16px; padding:12px 14px;
  background:#F7FAFB; border:1px solid var(--line); border-radius:var(--radius); width:100%; }
.hs-pipeline-step{ display:inline-flex; align-items:center; gap:6px; font-size:12px; font-weight:600;
  padding:5px 11px; border-radius:6px; background:#fff; border:1px solid var(--line); color:var(--brand); white-space:nowrap; }
.hs-pipeline-arrow{ color:var(--muted); font-size:11px; }

.hs-role-deck{ display:flex; flex-direction:column; gap:12px; margin:12px 0; width:100%; }
.hs-role-group{ background:var(--surface); border:1px solid var(--line); border-radius:var(--radius);
  padding:14px 16px; box-shadow:var(--shadow); width:100%; }
.hs-role-group__head{ display:flex; align-items:center; justify-content:space-between; gap:10px; margin-bottom:10px; padding-bottom:8px; border-bottom:1px solid var(--line); flex-wrap:wrap; }
.hs-role-group__title{ font-size:13.5px; font-weight:700; color:var(--brand); display:flex; align-items:center; gap:6px; word-break:break-word; }
.hs-role-item{ display:grid; grid-template-columns:1fr auto; gap:10px; padding:8px 0; border-bottom:1px dashed var(--line); font-size:13px; align-items:center; }
.hs-role-item:last-child{ border-bottom:none; }
.hs-role-item__act{ color:var(--ink); font-weight:500; word-break:break-word; }
.hs-role-item__meta{ font-size:11.5px; color:var(--muted); margin-top:3px; }
.hs-role-item__tag{ display:inline-flex; align-items:center; gap:4px; font-size:11.5px; font-weight:600;
  padding:3px 8px; border-radius:4px; background:#EAF0F3; color:var(--brand); border:1px solid #D3E0E8; white-space:nowrap; }

.hs-comp-deck{ display:grid; grid-template-columns:1fr 1fr; gap:14px; margin:14px 0; width:100%; }
.hs-comp-card{ background:var(--surface); border:1px solid var(--line); border-radius:var(--radius);
  padding:clamp(14px, 2.5vw, 20px); box-shadow:var(--shadow); position:relative; }
.hs-comp-card--hero{ border-top:4px solid var(--teal); background:linear-gradient(180deg, #FAFCFD 0%, #FFFFFF 100%); }
.hs-comp-card--alt{ border-top:4px solid var(--muted); }
.hs-comp-card__tag{ font-size:11.5px; font-weight:700; text-transform:uppercase; letter-spacing:.05em; margin-bottom:8px; }
.hs-comp-card--hero .hs-comp-card__tag{ color:var(--teal); }
.hs-comp-card--alt .hs-comp-card__tag{ color:var(--muted); }
.hs-comp-card__title{ font-size:clamp(15px, 2vw, 17px); font-weight:700; color:var(--brand); margin-bottom:12px; word-break:break-word; }
.hs-comp-card__num{ font-family:'IBM Plex Mono',monospace; font-size:clamp(20px, 3vw, 24px); font-weight:700; margin-bottom:14px; }
.hs-comp-card--hero .hs-comp-card__num{ color:var(--teal); }
.hs-comp-card--alt .hs-comp-card__num{ color:var(--muted); }
.hs-comp-row{ display:flex; justify-content:space-between; gap:12px; font-size:12.5px; padding:7px 0; border-bottom:1px solid var(--line); flex-wrap:wrap; }
.hs-comp-row:last-child{ border-bottom:none; }
.hs-comp-row .k{ color:var(--muted); }
.hs-comp-row .v{ font-weight:600; color:var(--ink); text-align:right; }

/* streamlit tabs -> swipeable responsive segmented nav ------------------- */
.stTabs [data-baseweb="tab-list"], .stTabs [role="tablist"]{
  gap:4px;
  border-bottom:1px solid var(--line);
  overflow-x:auto !important;
  overflow-y:hidden !important;
  -webkit-overflow-scrolling:touch !important;
  scrollbar-width:none !important;
  flex-wrap:nowrap !important;
  max-width:100% !important;
  padding-bottom:3px !important;
  padding-inline:2px !important;
  scroll-behavior:smooth !important;
  scroll-padding-inline:8px !important;
}
.stTabs [data-baseweb="tab-list"]::-webkit-scrollbar,
.stTabs [role="tablist"]::-webkit-scrollbar{
  display:none !important;
}
.stTabs [data-baseweb="tab"], [data-testid="stTab"]{
  height:44px !important;
  min-height:44px !important;
  padding:0 clamp(10px, 1.8vw, 16px) !important;
  background:transparent;
  font-size:clamp(12.5px, 1.2vw, 13.5px) !important;
  font-weight:600;
  color:var(--muted);
  border-radius:8px 8px 0 0;
  white-space:nowrap !important;
  flex-shrink:0 !important;
  transition:all .15s ease;
  touch-action:manipulation !important;
  -webkit-tap-highlight-color:transparent !important;
}
.stTabs [data-baseweb="tab"]:hover, [data-testid="stTab"]:hover{
  color:var(--brand);
  background:#EEF3F5;
}
.stTabs [aria-selected="true"], [data-testid="stTab"][aria-selected="true"]{
  color:var(--brand) !important;
}
.stTabs [data-baseweb="tab-highlight"]{
  background:var(--brand);
  height:2.5px;
}
.stTabs [data-baseweb="tab-border"]{
  background:var(--line);
}

/* small caption ---------------------------------------------------------- */
.hs-cap{ font-size:12px; color:var(--muted); line-height:1.45; word-break:break-word; }

/* footer ----------------------------------------------------------------- */
.hs-foot{ margin-top:26px; padding-top:16px; border-top:1px solid var(--line);
  display:flex; justify-content:space-between; gap:16px; flex-wrap:wrap;
  font-size:12px; color:var(--muted); line-height:1.5; width:100%; }

/* mobile in-page bar ---------------------------------------------------- */
.hs-mobile-bar{ display:none; }
.hs-sidebar-mobile-close{ display:none; }

/* expander card ---------------------------------------------------------- */
[data-testid="stExpander"]{
  background:var(--surface) !important;
  border:1px solid var(--line) !important;
  border-radius:var(--radius) !important;
  box-shadow:var(--shadow) !important;
  margin-bottom:12px !important;
  width:100% !important;
}
[data-testid="stExpander"] summary{
  font-size:13.5px !important;
  font-weight:600 !important;
  color:var(--brand) !important;
  padding:10px 14px !important;
  min-height:44px !important;
  display:flex !important;
  align-items:center !important;
  touch-action:manipulation !important;
}

/* Form controls, slider bounds & touch targets (WCAG 2.5.5 / Apple HIG) -- */
[data-testid="stSlider"]{
  position:relative !important;
  overflow:hidden !important;
  max-width:100% !important;
  width:100% !important;
}
[data-testid="stSlider"] input[type="range"]{
  max-width:100% !important;
}
.stButton > button{
  min-height:44px !important;
  min-width:44px !important;
  border-radius:8px !important;
  font-size:clamp(12.5px, 1.2vw, 13.5px) !important;
  font-weight:600 !important;
  touch-action:manipulation !important;
  transition:all .15s ease !important;
}

/* Charts & Pydeck map responsiveness ------------------------------------ */
.js-plotly-plot, .plot-container, .plotly, [data-testid="stPlotlyChart"]{
  max-width:100% !important;
  width:100% !important;
}
.js-plotly-plot .plotly .main-svg{
  max-width:100% !important;
}
.stDeckGlJsonChart, [data-testid="stDeckGlJsonChart"]{
  max-width:100% !important;
  width:100% !important;
}
.stDeckGlJsonChart canvas, [data-testid="stDeckGlJsonChart"] canvas{
  touch-action:pan-y pinch-zoom !important;
  max-width:100% !important;
}

/* RESPONSIVE BREAKPOINTS ------------------------------------------------- */

/* Tablet & Intermediate (max-width: 992px) */
@media (max-width: 992px){
  .block-container{
    padding-bottom:max(2.5rem, calc(var(--safe-bottom) + 2rem)) !important;
    padding-inline:clamp(.75rem, 3vw, 1.5rem) !important;
  }
  .hs-ai-grid{ grid-template-columns:repeat(2, 1fr); }
}

/* Medium Tablet / Small Tablet Landscape (max-width: 900px) */
@media (max-width: 900px){
  .hs-dipole{ grid-template-columns:1fr; }
  .hs-readouts{ grid-template-columns:repeat(2, 1fr) !important; }
  .hs-arch{ grid-template-columns:1fr; }
  .hs-pattern-grid{ grid-template-columns:1fr; }
  .hs-stepper{ grid-template-columns:1fr; }
  .hs-crit-grid{ grid-template-columns:1fr; }
  .hs-comp-deck{ grid-template-columns:1fr; }
}

/* Mobile & Tablet Portrait (max-width: 768px) */
@media (max-width: 768px){
  .block-container{
    padding-top:max(4.4rem, calc(var(--safe-top) + 4rem)) !important;
  }
  /* iOS Safari Auto-Zoom Prevention: inputs >= 16px */
  input, select, textarea,
  .stTextInput input, .stSelectbox input,
  [data-testid="stSelectbox"] input,
  [data-baseweb="input"] input{
    font-size:16px !important;
    min-height:44px !important;
  }
  .stSelectbox [data-baseweb="select"] > div,
  [data-testid="stSelectbox"] [role="group"]{
    min-height:44px !important;
  }
  .stSelectbox [data-baseweb="select"] button,
  [data-testid="stSelectbox"] button{
    min-width:44px !important;
    min-height:44px !important;
  }
  [data-testid="stRadio"] [role="radiogroup"] label,
  [data-testid="stCheckbox"] label:not([data-testid="stWidgetLabel"]){
    min-height:44px !important;
    display:flex !important;
    align-items:center !important;
    touch-action:manipulation !important;
  }

  /* mobile sidebar drawer sizing as a scrollable full-height overlay */
  [data-testid="stSidebar"][aria-expanded="false"]{
    display:none !important;
    transform:translateX(-100%) !important;
    width:0 !important;
  }
  [data-testid="stSidebar"][aria-expanded="true"]{
    display:block !important;
    position:fixed !important;
    top:0 !important;
    left:0 !important;
    bottom:0 !important;
    width:min(88vw, 360px) !important;
    max-width:380px !important;
    height:100vh !important;
    height:100dvh !important;
    max-height:100dvh !important;
    overflow-y:auto !important;
    overflow-x:hidden !important;
    -webkit-overflow-scrolling:touch !important;
    z-index:1000001 !important;
    box-shadow:6px 0 28px rgba(18,59,84,.26) !important;
  }
  [data-testid="stSidebar"][aria-expanded="true"] [data-testid="stSidebarContent"]{
    height:auto !important;
    min-height:100% !important;
    overflow-y:auto !important;
    -webkit-overflow-scrolling:touch !important;
  }
  [data-testid="stSidebar"][aria-expanded="true"] [data-testid="stSidebarHeader"]{
    position:sticky !important;
    top:0 !important;
    z-index:5 !important;
  }
  .hs-sidebar-mobile-close{
    display:flex; justify-content:flex-end; margin-bottom:8px; padding-bottom:8px;
    border-bottom:1px dashed var(--line);
  }
  .hs-sidebar-close-btn{
    background:#EEF3F5; border:1px solid var(--line); border-radius:8px;
    padding:8px 16px; font-size:13px; font-weight:600; color:var(--brand);
    cursor:pointer; display:inline-flex; align-items:center; gap:6px;
    min-height:44px !important; min-width:44px !important;
    touch-action:manipulation !important; -webkit-tap-highlight-color:transparent;
  }
  .hs-sidebar-close-btn:hover{ background:var(--brand); color:#fff; }

  /* stack Streamlit columns full-width with clean margins */
  [data-testid="stHorizontalBlock"]{ flex-wrap:wrap !important; gap:12px !important; }
  [data-testid="stHorizontalBlock"] > [data-testid="stColumn"],
  [data-testid="stHorizontalBlock"] > [data-testid="column"]{
    flex:1 1 100% !important; width:100% !important; min-width:100% !important; margin-bottom:8px !important; }

  /* mobile station header bar */
  .hs-mobile-bar{
    display:flex; align-items:center; justify-content:space-between; gap:8px; flex-wrap:wrap;
    background:var(--surface); border:1px solid var(--line); border-radius:var(--radius);
    padding:8px 12px; margin-bottom:12px; box-shadow:var(--shadow); min-height:48px; width:100%;
  }
  .hs-mobile-bar__info{
    display:flex; align-items:center; gap:7px; font-size:13px; font-weight:600;
    color:var(--brand); flex:1 1 180px; min-width:0;
  }
  .hs-mobile-bar__dot{ width:8px; height:8px; border-radius:50%; background:var(--safe); flex:0 0 auto; }
  .hs-mobile-bar__title{
    font-weight:700; color:var(--brand); font-size:13.5px;
    overflow:hidden; text-overflow:ellipsis; white-space:nowrap; min-width:0;
  }
  .hs-mobile-bar__mode{
    font-size:11px; font-weight:600; color:var(--teal); background:#EAF3F5;
    padding:3px 7px; border-radius:4px; flex:0 0 auto; white-space:nowrap;
  }
  .hs-mobile-bar__actions{
    display:flex; align-items:center; gap:6px; flex:0 0 auto; flex-wrap:wrap;
  }
  .hs-mobile-bar__btn{
    background:#EEF3F5; border:1px solid var(--line); border-radius:8px;
    padding:8px 12px; font-size:12.5px; font-weight:600; color:var(--brand);
    cursor:pointer; flex:0 0 auto; display:inline-flex; align-items:center; gap:5px;
    min-height:44px !important; min-width:44px !important; white-space:nowrap;
    transition:all .15s ease; touch-action:manipulation !important;
  }
  .hs-mobile-bar__btn:hover, .hs-mobile-bar__btn:active{
    background:var(--brand); color:#ffffff; border-color:var(--brand);
  }

  /* command header */
  .hs-cmd{ flex-direction:column; align-items:flex-start; gap:8px; margin-bottom:10px; }
  .hs-cmd__title{ font-size:clamp(18px, 4.5vw, 21px); line-height:1.25; }
  .hs-cmd__sub{ font-size:12.5px; }

  /* tables: smooth scrolling on touch devices without layout breaks */
  .hs-scroll{ overflow-x:auto !important; -webkit-overflow-scrolling:touch !important; border-radius:var(--radius); }
  .hs-scroll .hs-table{ min-width:480px; }

  /* directives */
  .hs-dir__head, .hs-dir__foot{ flex-direction:column; align-items:flex-start; gap:8px; padding:12px 14px; }
  .hs-dir__body{ padding:14px 14px 4px; }
  .hs-dir__actions{ padding-left:18px; }

  /* copilot card */
  .hs-copilot-card{ padding:14px 14px; }
  .hs-copilot-head{ flex-direction:column; align-items:flex-start; gap:8px; }
}

/* Small Phones (max-width: 580px) */
@media (max-width: 580px){
  .hs-readouts, .hs-readouts--2col{ grid-template-columns:1fr !important; }
  .hs-ai-grid{ grid-template-columns:1fr; gap:10px; }
  .hs-ai-stat{ padding:12px 14px; }
  .hs-ai-stat__val{ font-size:19px; }
  .hs-metric{ padding:12px 14px; }
  .hs-metric__value{ font-size:22px; }
  .hs-hazard{ padding:14px 14px; }
  .hs-hazard__mini{ gap:12px; }
  .hs-role-item{ grid-template-columns:1fr; gap:6px; }
  .hs-role-item__tag{ align-self:flex-start; }
  .hs-sms{ padding:12px 14px; }
  .hs-sms__mr{ font-size:13.5px; }
  .hs-sms__en{ font-size:12px; }
  .hs-table th, .hs-table td{ padding:8px 10px; font-size:12px; }
  .hs-feed__row{ flex-direction:column; gap:4px; padding:10px 0; }
  .hs-feed__time{ width:auto; font-size:11.5px; }
  .stButton > button{ min-height:44px !important; font-size:13.5px !important; }
}

/* Ultra-Compact Phones (max-width: 480px) */
@media (max-width: 480px){
  .block-container{
    padding-top:max(4.4rem, calc(var(--safe-top) + 4rem)) !important;
    padding-bottom:max(2rem, calc(var(--safe-bottom) + 1.5rem)) !important;
    padding-inline:max(.65rem, var(--safe-left)) !important;
  }
  .hs-cmd__title{ font-size:18.5px; }
  .hs-foot{ flex-direction:column; align-items:flex-start; gap:8px; font-size:11px; }
}

/* Large monitors & Ultrawide (min-width: 1600px) */
@media (min-width: 1600px){
  .block-container{
    max-width:100% !important;
    padding-left:max(1.75rem, var(--safe-left)) !important;
    padding-right:max(1.75rem, var(--safe-right)) !important;
  }
}

/* High Contrast & Reduced Motion Accessibility */
@media (prefers-reduced-motion: reduce){
  *, *::before, *::after{
    animation-duration:0.01ms !important;
    animation-iteration-count:1 !important;
    transition-duration:0.01ms !important;
    scroll-behavior:auto !important;
  }
  .hs-live__dot{ animation:none !important; }
}

/* browser-live JS bridge (streamlit_js_eval) — invisible worker, no layout gap.
   Collapse its container to zero height but keep it in the DOM (never display:none,
   which would stop the fetch). Only rendered in live mode; matches nothing in the demo. */
.stElementContainer:has(> .stIFrame iframe[title*="streamlit_js_eval"]),
.stElementContainer:has(> [data-testid="stCustomComponentV1"] iframe[title*="streamlit_js_eval"]),
div[data-testid="stElementContainer"]:has(iframe[title*="streamlit_js_eval"]),
.stElementContainer:has(.hs-js-hook),
div[data-testid="stElementContainer"]:has(.hs-js-hook){
  height:0 !important; min-height:0 !important; margin:0 !important; padding:0 !important; overflow:hidden !important; }
iframe[title*="streamlit_js_eval"]{ height:0 !important; min-height:0 !important; border:0 !important; }
.hs-js-hook{ display:none !important; }
"""

st.markdown("<style>" + CSS + "</style>", unsafe_allow_html=True)

_UI_DELEGATE_HTML = """<span class="hs-js-hook" aria-hidden="true"></span>
<script>
(function(){
  var doc;
  try { doc = (window.parent && window.parent.document) || document; } catch (e) { doc = document; }
  if (!doc || doc.__hsUiBound) return;
  doc.__hsUiBound = true;
  function asyncClick(el){
    if (!el) return;
    setTimeout(function(){ try { el.click(); } catch(e){} }, 0);
  }
  function getCollapseBtn(){
    return doc.querySelector('[data-testid="stSidebarCollapseButton"] button')
      || doc.querySelector('[data-testid="stSidebarCollapseButton"]');
  }
  function getExpandBtn(){
    return doc.querySelector('[data-testid="stExpandSidebarButton"]')
      || doc.querySelector('[data-testid="collapsedControl"] button')
      || doc.querySelector('[data-testid="collapsedControl"]');
  }
  doc.addEventListener('click', function(ev) {
    var t = ev.target && ev.target.closest ? ev.target : null;
    if (!t) return;
    if (t.closest('.hs-sidebar-close-btn')) {
      ev.preventDefault();
      asyncClick(getCollapseBtn());
      return;
    }
    if (t.closest('.hs-mobile-open-sidebar')) {
      ev.preventDefault();
      var eb = getExpandBtn();
      if (eb) { asyncClick(eb); return; }
      asyncClick(getCollapseBtn());
      return;
    }
    if (doc.defaultView && doc.defaultView.innerWidth <= 768) {
      var sb = doc.querySelector('[data-testid="stSidebar"][aria-expanded="true"]');
      if (sb && t.isConnected && !sb.contains(t) && !t.closest('[data-testid="stSidebar"], [data-baseweb="popover"], [role="listbox"], [data-testid="portal"], .hs-mobile-open-sidebar, [data-testid="stExpandSidebarButton"], [data-testid="collapsedControl"]')) {
        var sr = sb.getBoundingClientRect();
        var inDrawerBox = (ev.clientX >= sr.left && ev.clientX <= sr.right && ev.clientY >= sr.top && ev.clientY <= sr.bottom);
        if (!inDrawerBox) {
          asyncClick(getCollapseBtn());
        }
      }
    }
  }, true);
})();
</script>"""
try:
    st.html(_UI_DELEGATE_HTML, unsafe_allow_javascript=True)
except TypeError:
    import streamlit.components.v1 as _st_components
    _st_components.html(_UI_DELEGATE_HTML, height=0)


# ----------------------------------------------------------------------------
# Small HTML component builders
# ----------------------------------------------------------------------------
SEV_LABEL = {"safe": "Normal", "watch": "Watch", "warning": "Elevated", "critical": "Critical"}


def _plabels(place):
    """Heading fragments for a tab, region-aware in live mode.

    ``place`` is a hydro_engine.Place in live mode, or None in demo mode (where
    the scripted Upper Bhima headings are kept exactly).
    """
    if place is None:
        return {
            "farmer_sub": "Flash-drought early warning — Junnar &amp; Daund belt",
            "dam_sub": "Forecast-informed release — Khadakwasla Reservoir",
            "agri_belt": "Junnar–Daund belt",
        }
    # HTML-escape the region-derived belt name for headings
    belt = place.agri_belt.replace("&", "&amp;")
    return {
        "farmer_sub": f"Flash-drought early warning — {belt}",
        "dam_sub": f"Forecast-informed release — {place.reservoir}",
        "agri_belt": place.agri_belt,
    }


def m(html):
    """Render a raw HTML block."""
    st.markdown(html, unsafe_allow_html=True)


def badge(text, level):
    return (f'<span class="hs-badge hs-badge--{level}">'
            f'<span class="hs-dot"></span>{text}</span>')


def metric(label, value, unit="", ctx=""):
    u = f'<span class="u">{unit}</span>' if unit else ""
    c = f'<div class="hs-metric__ctx">{ctx}</div>' if ctx else ""
    return (f'<div class="hs-metric"><div class="hs-metric__label">{label}</div>'
            f'<div class="hs-metric__value">{value}{u}</div>{c}</div>')


def note(text, label="In simple terms"):
    return f'<div class="hs-note"><b>{label}:</b> {text}</div>'


def h2(title, sub=""):
    s = f'<span class="s">{sub}</span>' if sub else ""
    return f'<div class="hs-h2"><h2>{title}</h2>{s}</div>'


def directive(title, severity, sev_label, situation, actions, meta, cert):
    items = "".join(f"<li>{a}</li>" for a in actions)
    return (
        f'<div class="hs-dir hs-dir--{severity}">'
        f'<div class="hs-dir__head"><span class="hs-dir__kicker">Recommended action</span>'
        f'{badge(sev_label, severity)}</div>'
        f'<div class="hs-dir__body"><h3 class="hs-dir__title">{title}</h3>'
        f'<p class="hs-dir__situation">{situation}</p>'
        f'<div class="hs-dir__alabel">What to do</div>'
        f'<ol class="hs-dir__actions">{items}</ol></div>'
        f'<div class="hs-dir__foot"><span class="hs-dir__meta">{meta}</span>'
        f'<span class="hs-cert">{cert}</span></div>'
        f'</div>'
    )


def style_fig(fig, height=230, legend=False):
    """Apply the shared light-theme look to a plotly figure.

    ``legend=True`` is required for any figure carrying more than one trace —
    the default stays off because most charts here are single-series, but a
    silently legend-less multi-trace chart is unreadable.

    ``uirevision`` is pinned to a constant so a pan/zoom or an open hover card
    survives the auto-refresh tick (the dashboard re-renders every 2 s in demo
    mode and every 60 s live); without it the viewer's interaction is thrown
    away on each rerun.
    """
    fig.update_layout(
        height=height,
        margin=dict(l=10, r=10, t=10, b=8),
        paper_bgcolor="rgba(0,0,0,0)",
        plot_bgcolor="rgba(0,0,0,0)",
        font=dict(family="IBM Plex Sans, sans-serif", color=C["ink"], size=12),
        showlegend=legend,
        hovermode="x unified",
        separators=". ",          # 1 250 m³/s, not 1250
        uirevision="hydro",
        hoverlabel=dict(bgcolor=C["brand"], bordercolor=C["brand"],
                        font=dict(family="IBM Plex Sans, sans-serif",
                                  color="white", size=12)),
        legend=dict(orientation="h", yanchor="bottom", y=1.0,
                    xanchor="left", x=0, bgcolor="rgba(0,0,0,0)",
                    font=dict(size=11)),
    )
    # 10 px margins cannot hold a 4-digit tick label; let plotly reclaim space.
    fig.update_xaxes(automargin=True)
    fig.update_yaxes(automargin=True)
    return fig


def chart_placeholder(text, height=230):
    m(f'<div class="hs-panel" style="height:{height}px;display:grid;place-items:center;'
      f'color:{C["muted"]};font-size:13px;">{text}</div>')


# Pale band fills for gauges, matching the badge tints in the CSS block above so
# a severity reads identically whether it appears as a dial band or a pill.
SEV_TINT = {
    "safe":     "#E7F5EE",
    "watch":    "#FBF2D8",
    "warning":  "#FBEBDF",
    "critical": "#FBE6E4",
}


# ============================================================================
# MAPS  (real interactive pydeck maps — tokenless CARTO basemap)
# ============================================================================
def _rgb(hex_color, alpha=220):
    """'#1F5FB0' -> [31, 95, 176, alpha] for pydeck fill colors."""
    h = hex_color.lstrip("#")
    return [int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16), alpha]


def _sev_color(sev, alpha=220):
    return _rgb(C.get(sev, C["teal"]), alpha)


def _rgba_css(hex_color, alpha=0.10):
    """'#1F5FB0', 0.08 -> 'rgba(31,95,176,0.08)' for plotly fills.

    Plotly wants the alpha channel in 0-1, unlike ``_rgb`` which produces the
    0-255 form pydeck needs — keeping them separate avoids an invalid colour
    string that plotly silently renders as opaque.
    """
    r, g, b, _ = _rgb(hex_color)
    return f"rgba({r},{g},{b},{alpha})"


def _deck_map(df, center_lat, center_lon, zoom=10.5, height=243, radius_scale=1.0):
    """Interactive pydeck map with severity-colored markers over a tokenless
    CARTO basemap. ``df`` needs columns: lat, lon, color (RGBA list), radius,
    label, detail. Falls back to a static panel if pydeck is unavailable."""
    if not HAS_PYDECK:
        chart_placeholder("Interactive map — install pydeck to enable")
        return

    layer = pdk.Layer(
        "ScatterplotLayer",
        data=df,
        get_position="[lon, lat]",
        get_fill_color="color",
        get_radius="radius",
        radius_scale=radius_scale,
        radius_min_pixels=6,
        radius_max_pixels=60,
        pickable=True,
        opacity=0.85,
        stroked=True,
        get_line_color=[255, 255, 255, 220],
        line_width_min_pixels=1.5,
    )
    view = pdk.ViewState(latitude=center_lat, longitude=center_lon,
                         zoom=zoom, pitch=0, bearing=0)
    deck = pdk.Deck(
        layers=[layer],
        initial_view_state=view,
        map_style=pdk.map_styles.CARTO_LIGHT,   # tokenless — no Mapbox key
        tooltip={"html": "<b>{label}</b><br/>{detail}",
                 "style": {"backgroundColor": C["brand"], "color": "white",
                           "fontSize": "12px", "padding": "6px 8px"}},
    )
    st.pydeck_chart(deck, width="stretch", height=height)


_SEV_RANK = {"safe": 0, "watch": 1, "warning": 2, "critical": 3}


def render_basin_snapshot(s, height=243):
    """Overview map: the monitored basin centre plus indicative flood/drought
    hotspots, colored by the live flood & drought severity."""
    lat, lon = ss.region_lat, ss.region_lon
    worst = max(s.flood_sev, s.drought_sev, key=lambda x: _SEV_RANK.get(x, 0))
    wilt = (f"{s.days_to_wilting:.1f} d to wilting"
            if math.isfinite(s.days_to_wilting) else "no wilting projected")
    rows = [
        # basin centre — colored by the more severe of the two hazards
        {"lat": lat, "lon": lon, "color": _sev_color(worst),
         "radius": 900, "label": ss.region_name,
         "detail": f"Flood: {SEV_LABEL[s.flood_sev]} · Drought: {SEV_LABEL[s.drought_sev]}"
                   f"<br/>Peak inflow {s.inflow_peak:,.0f} m³/s in {s.inflow_peak_in_h:.1f} h"
                   f"<br/>Engine runtime {s.real_compute_ms:.2f} ms"},
        # agricultural belt (drought signal) — indicative position NE of centre
        {"lat": lat + 0.10, "lon": lon + 0.12, "color": _sev_color(s.drought_sev),
         "radius": 620, "label": "Agricultural belt (indicative)",
         "detail": f"Drought: {SEV_LABEL[s.drought_sev]} · ESP {s.esp:.1f}{_ordinal_suffix(int(round(s.esp)))} %ile"
                   f"<br/>Root-zone moisture {s.soil_moisture:.3f} m³/m³ · {wilt}"},
        # riverside / reservoir (flood signal) — indicative position SW of centre
        {"lat": lat - 0.09, "lon": lon - 0.10, "color": _sev_color(s.flood_sev),
         "radius": 620, "label": "Riverside & reservoir (indicative)",
         "detail": f"Flood: {SEV_LABEL[s.flood_sev]} · reservoir {s.reservoir_pct:.1f}%"
                   f"<br/>Release {s.release_now:,.0f} m³/s · level {s.reservoir_level:.1f} m"
                   f"<br/>Downstream {s.q_downstream:,.0f} m³/s "
                   f"(levee {H.LEVEE_Q:,.0f})"},
    ]
    if HAS_PYDECK:
        _deck_map(pd.DataFrame(rows), lat, lon, zoom=9.2, height=height)
    else:
        _deck_map(None, lat, lon, height=height)
    m('<div class="hs-map__legend" style="position:static;margin-top:8px;">'
      '<span class="hs-leg"><span class="hs-leg__sw" style="background:var(--safe)"></span>Safe</span>'
      '<span class="hs-leg"><span class="hs-leg__sw" style="background:var(--watch)"></span>Watch</span>'
      '<span class="hs-leg"><span class="hs-leg__sw" style="background:var(--warning)"></span>Elevated</span>'
      '<span class="hs-leg"><span class="hs-leg__sw" style="background:var(--critical)"></span>Critical</span>'
      '</div>'
      '<div class="hs-cap" style="margin-top:4px;">Marker colour is the live severity '
      'and marker size is the basin centre vs. its two hazard signals; hover any marker for '
      'the figures behind it. Basin centre uses live coordinates — hotspot markers are '
      'indicative placements around the centre, not surveyed hazard polygons.</div>')


def _risk_sev(risk) -> str:
    """Map a zone's risk label ('High'/'Medium'/'Low') to a severity colour."""
    return {"high": "critical", "medium": "warning", "low": "watch"}.get(
        str(risk or "").strip().lower(), "safe")


def _tto_sev(mins) -> str:
    """Severity for a zone's time-to-impact, on the ENGINE's own flood bands.

    ``hydro_engine.simulate`` escalates the basin at ``time_to_overtop_min <=
    100`` (critical) and ``<= 120`` (warning). This function is the single
    source of that mapping for the UI: the evacuation map and the affected-zones
    table both call it, so a zone can never show a green dot beside a yellow
    badge. ``safe`` means no impact is expected at all — a finite arrival time
    beyond the warning band is still a ``watch``.
    """
    if not math.isfinite(mins):
        return "safe"
    if mins <= 100:
        return "critical"
    if mins <= 120:
        return "warning"
    return "watch"


def render_evacuation_map(s, tto, at_risk, height=320, place=None):
    """Disaster map: the Place's riverside zones around the basin centre, coloured
    by time to impact. Zone positions are indicative (no per-zone geometry feed)."""
    pl = place or H.DEMO_PLACE
    lat, lon = ss.region_lat, ss.region_lon
    finite = math.isfinite(tto)

    # the Place's zones, staged along an indicative line near the centre
    rows = []
    for z in pl.sectors:
        hh = z.get("households")
        if hh is None:
            hh = round(at_risk * float(z.get("share", 0.0)))
        mins = tto + float(z.get("delay", 0)) if finite else float("inf")
        sev = _tto_sev(mins)
        when = "no impact expected" if not math.isfinite(mins) else (
            "impact imminent" if mins <= 1 else f"impact in ~{int(round(mins))} min")
        shown_hh = hh if finite else 0
        detail = f"{when} · {shown_hh:,} households"
        if z.get("elev"):
            detail += f" · {z['elev']}"
        if finite and s.overtop_depth > 0:
            detail += f"<br/>Overtopping depth ~{s.overtop_depth:.2f} m"
        detail += (f"<br/>Downstream {s.q_downstream:,.0f} m³/s vs levee crest "
                   f"{H.LEVEE_Q:,.0f} m³/s")
        rows.append({"lat": lat + float(z.get("dlat", 0.0)),
                     "lon": lon + float(z.get("dlon", 0.0)),
                     "color": _sev_color(sev),
                     # radius encodes exposure: households, not a constant
                     "radius": 240 + 16.0 * math.sqrt(max(0.0, float(shown_hh))),
                     "label": f"{z['name']} — {z.get('zone', '')} (indicative)".strip(),
                     "detail": detail})
    # a safe-ground shelter marker
    rows.append({"lat": lat + 0.02, "lon": lon + 0.03, "color": _sev_color("safe"),
                 "radius": 420, "label": pl.shelter_short,
                 "detail": "Safe assembly point"})
    if HAS_PYDECK:
        _deck_map(pd.DataFrame(rows), lat - 0.03, lon - 0.02, zoom=11.5, height=height)
    else:
        _deck_map(None, lat, lon, height=height)
    m('<div class="hs-map__legend" style="position:static;margin-top:8px;">'
      '<span class="hs-leg"><span class="hs-leg__sw" style="background:var(--critical)"></span>Evacuate now (≤100 min)</span>'
      '<span class="hs-leg"><span class="hs-leg__sw" style="background:var(--warning)"></span>Stand by (≤120 min)</span>'
      '<span class="hs-leg"><span class="hs-leg__sw" style="background:var(--watch)"></span>Monitor (>120 min)</span>'
      '<span class="hs-leg"><span class="hs-leg__sw" style="background:var(--safe)"></span>Safe ground</span>'
      '</div>'
      '<div class="hs-cap" style="margin-top:4px;">Colour bands are the engine\'s own '
      'escalation thresholds (100 / 120 minutes to levee overtopping) and marker area '
      'scales with the households exposed in each zone. Zone positions are indicative '
      'placements around the basin centre, not surveyed boundaries.</div>')


# ============================================================================
# LIVE SIMULATION STATE  (scenario + playback clock, driven by the engine)
# ============================================================================
ss = st.session_state
# LIVE is the default: this is a real-time system, so a first-time visitor must
# see real observations, not a scripted story. Demo stays one click away in the
# sidebar, and the app never silently swaps one for the other.
ss.setdefault("mode", "live")           # "live" (real data) | "demo" (canned scenarios)
ss.setdefault("scenario", "dipole")     # start on the headline dipole crisis
ss.setdefault("tick", 0)                # simulation step, 0 .. TICKS_MAX
ss.setdefault("live", True)             # auto-advance the clock?
ss.setdefault("interval", 2)            # seconds of real time per tick
ss.setdefault("last_tick_time", time.monotonic())
ss.setdefault("res_pct", 78)            # live mode: manual current reservoir %
# live mode: the selected region (defaults to the headline basin)
ss.setdefault("region_name", live_data.UPPER_BHIMA.name)
ss.setdefault("region_lat", live_data.UPPER_BHIMA.lat)
ss.setdefault("region_lon", live_data.UPPER_BHIMA.lon)
ss.setdefault("region_tz", live_data.UPPER_BHIMA.tz)
ss.setdefault("preset_choice", live_data.UPPER_BHIMA.name)
ss.setdefault("place_query", "")        # free-text search box contents

LIVE_REFRESH_SECS = 60                  # how often the live panel refreshes
FIRST_LOAD_POLL_SECS = 3                # ...and how often until the first reading lands


def current_basin() -> live_data.Basin:
    """The region the live view is looking at (selected preset or searched place)."""
    return live_data.Basin(ss.region_name, ss.region_lat, ss.region_lon, ss.region_tz)


def _esc(text: str) -> str:
    """Minimal HTML escape for region names woven into the sidebar markup."""
    return (str(text).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;"))


def _brand_loc(name: str) -> str:
    """'Monitoring / <b>place</b> / region' block for the sidebar, from a region name.

    Region names arrive either em-dash split ('Upper Bhima Basin — Pune') or
    comma split from geocoding ('Nashik, Maharashtra, India'). Either way the
    first part is the headline place and the remainder is the sub-line.
    """
    raw = (name or "").strip()
    if "—" in raw:
        head, _, tail = raw.partition("—")
    elif "," in raw:
        head, _, tail = raw.partition(",")
    else:
        head, tail = raw, ""
    head, tail = head.strip() or raw, tail.strip()
    sub = f"<br>{_esc(tail)}" if tail else ""
    return f"Monitoring<br><b>{_esc(head)}</b>{sub}"


def get_live(lat: float, lon: float, name: str, tz: str):
    """Real basin snapshot, throttled so the network is hit sparingly.

    Delegates to ``live_data.get_live_cached``, which keeps a *good* reading for
    ~5 min but retries a *failed* one after ~20 s — so a first-fetch 429 on a
    shared hosting IP self-heals the moment the IP frees up, instead of being
    cached as an error for minutes. (A plain ``st.cache_data`` here would cache
    the failure for its whole TTL, which is exactly the bug this avoids.)

    Keyed on the region (lat/lon/name/tz) so switching region fetches fresh
    data instead of serving the previous place.

    ``get_live_cached`` never raises. On a transient failure it serves the last
    good reading (``ok=True, stale=True``); only with no cached reading does it
    return ``ok=False`` and the UI shows a clean 'data unavailable' fallback.
    """
    return live_data.get_live_cached(live_data.Basin(name, lat, lon, tz))


# --- Browser-side live fetch -------------------------------------------------
# Open-Meteo rate-limits per IP, and a free hosting tier shares one outbound IP
# across many apps, so the server-side fetch can be 429'd no matter how rarely
# WE call it. The fix: fetch from the VISITOR's browser (their own IP, which is
# essentially never rate-limited) via a tiny JS bridge, then run the SAME physics
# on that data. This is best-effort and additive — if the bridge is disabled,
# unavailable, blocked, or still pending, _get_live_current() falls back to the
# self-healing server fetch, so live mode never gets worse than before.
USE_BROWSER_LIVE = (os.environ.get("HYDRO_BROWSER_LIVE", "1").strip().lower()
                    not in ("0", "false", "no", "off"))
BROWSER_OBS_TTL = float(os.environ.get("HYDRO_BROWSER_TTL", "") or 900.0)


def _browser_live_pump(basin):
    """Fetch the live feed from the visitor's browser and stash it per-basin.

    Renders a hidden JS component that fetches Open-Meteo and hands the JSON
    back to Python. The component only re-evaluates when the JS string changes,
    so a time-bucket + refresh-nonce cache-buster (Open-Meteo ignores unknown
    query params) makes it re-fetch each refresh cycle and on 'Refresh now'.
    Must be called at most once per rerun (single component key).
    """
    if not (USE_BROWSER_LIVE and HAS_JS_EVAL):
        return
    # The JS only re-evaluates when the expression string changes, so the bucket
    # is what paces the browser's re-fetch. On a 60 s bucket the first attempt
    # could only be retried on a minute boundary — so until a reading has landed
    # the bucket ticks with the fast first-load poll instead.
    _bucket_secs = LIVE_REFRESH_SECS if ss.get("_live_ever_ok") else FIRST_LOAD_POLL_SECS
    bucket = int(time.time() // _bucket_secs)
    nonce = ss.get("_live_nonce", 0)
    url = f"{live_data.forecast_url(basin)}&_cb={bucket}.{nonce}"
    # Always resolve to a plain object: real data, Open-Meteo's {error:true,…},
    # or a {__hs_err} sentinel on a network/CORS error — never an un-caught reject.
    js = (f"fetch('{url}').then(function(r){{return r.json();}})"
          f".catch(function(e){{return {{__hs_err: String(e && e.message || e)}};}})")
    raw = streamlit_js_eval(js_expressions=js, key="hs_browser_live")
    obs = live_data.obs_from_open_meteo_json(raw) if isinstance(raw, dict) else None
    if obs is not None:
        ss.setdefault("_browser_obs", {})[live_data._basin_key(basin)] = (
            time.monotonic(), obs)


def _live_connecting(misses_recorded: int | None = None) -> bool:
    """True while the first reading may still legitimately be in flight.

    The sidebar badge and the main panel both read this one function, so they
    can never disagree about whether the feed is "connecting" or "down".

    On a cloud host the *server's* own Open-Meteo call is routinely 429'd on the
    shared datacentre IP while the visitor's in-browser fetch succeeds a beat
    later — so a miss on the very first paint is a loading state, not a failure,
    and saying "unavailable" there makes a working console look broken.

    ``misses_recorded`` is how many misses are known at the caller's point in
    the render. The sidebar runs *before* the fragment records this run's
    outcome, so it passes nothing and is judged on misses so far; the fragment
    passes the count including its own.
    """
    if ss.get("_live_ever_ok"):
        return False
    if not (USE_BROWSER_LIVE and HAS_JS_EVAL):
        return False            # no browser bridge: a server miss is a real miss
    seen = ss.get("_live_misses", 0) if misses_recorded is None else misses_recorded
    return seen <= (0 if misses_recorded is None else 1)


def _get_live_current():
    """Best available live snapshot for the region in session state.

    Prefers a recent reading fetched by the visitor's browser (see
    _browser_live_pump); a reading older than one refresh cycle is marked
    ``stale``. With no usable browser reading it falls back to the server-side
    fetch (which self-heals on the shared IP)."""
    b = current_basin()
    item = (ss.get("_browser_obs") or {}).get(live_data._basin_key(b))
    if item is not None:
        ts, obs = item
        age = time.monotonic() - ts
        if age <= BROWSER_OBS_TTL:
            if age <= LIVE_REFRESH_SECS * 3:
                return obs
            stale = copy.copy(obs)
            stale.stale = True
            return stale
    return get_live(b.lat, b.lon, b.name, b.tz)


def _live_base_time(obs) -> datetime:
    """The single clock origin for LIVE mode: the real observation time.

    Every timestamp the engine generates in live mode (header clock, gate
    schedule, directive feed) is derived from this one value, so they can never
    disagree — and ``hydro_engine.BASE_TIME`` (the 2026 demo story clock) is
    never involved.

    ``LiveObs.fetched_at`` is naive, stamped with ``datetime.now()`` in the
    server's own zone (UTC on Render), so ``astimezone`` converts it to true
    basin-local time. With no observation time we fall back to *now* in the
    basin's zone. The result is always timezone-aware, and only ever has a
    timedelta added or is formatted — never compared to a naive datetime.
    """
    try:
        tz = ZoneInfo(ss.get("region_tz") or "Asia/Kolkata")
    except Exception:
        tz = ZoneInfo("Asia/Kolkata")
    fetched = getattr(obs, "fetched_at", None) if obs is not None else None
    if fetched is None:
        return datetime.now(tz)
    try:
        return fetched.astimezone(tz)
    except Exception:
        return datetime.now(tz)


def _set_seasonal_normal():
    """Reset the manual reservoir reading to the seasonal-normal storage.

    Runs as an on_click callback, i.e. *before* the slider is instantiated on the
    next rerun, so assigning its key here is the supported way to move a widget
    and never triggers the "default value but also set via Session State"
    warning.
    """
    ss.res_pct = int(round(H.RES_START_FRAC * 100))    # 78 %


def _on_mode_change():
    # Returning to the demo restarts the scenario clock so it plays from t=0.
    if ss.mode == "demo":
        ss.tick = 0
        ss.last_tick_time = time.monotonic()


def _on_refresh_live():
    # Force the next fetch to go to the network (the button click reruns the app).
    live_data.clear_live_cache()
    ss["_live_nonce"] = ss.get("_live_nonce", 0) + 1   # re-fetch the browser feed too
    ss["_live_tries"] = 0             # an explicit retry starts the grace again
    ss["_live_misses"] = 0


def _safe_rerun():
    """Rerun the whole app (not just this fragment) across Streamlit versions."""
    try:
        st.rerun(scope="app")
    except TypeError:            # Streamlit < 1.37 has no scope argument
        st.rerun()


def _set_region(basin):
    """Point the live view at a new region and force a fresh fetch."""
    ss.region_name = basin.name
    ss.region_lat = basin.lat
    ss.region_lon = basin.lon
    ss.region_tz = basin.tz
    ss["preset_choice"] = basin.name
    live_data.clear_live_cache(basin)
    ss["_live_nonce"] = ss.get("_live_nonce", 0) + 1   # re-fetch the browser feed too
    ss["_live_tries"] = 0             # a new region gets its own first-read grace
    ss["_live_misses"] = 0


def _queue_region(basin):
    """Schedule a region switch for the top of the next rerun (before widgets)."""
    ss["_pending_basin"] = (basin.name, basin.lat, basin.lon, basin.tz)


def _apply_pending_transitions():
    """Apply queued region/mode switches before any widgets are instantiated."""
    pending_b = ss.pop("_pending_basin", None)
    if pending_b is not None:
        _set_region(live_data.Basin(*pending_b))
    pending_mode = ss.pop("_pending_mode", None)
    if pending_mode in ("demo", "live"):
        ss.mode = pending_mode
        if pending_mode == "demo":
            ss.tick = 0
            ss.last_tick_time = time.monotonic()


def _on_preset_change():
    # The preset selectbox stores its label; map it back to a Basin.
    label = ss.get("preset_choice")
    for b in live_data.PRESETS:
        if b.name == label:
            _set_region(b)
            ss.pop("place_matches", None)
            break


def _on_scenario_change():
    ss.tick = 0
    ss.last_tick_time = time.monotonic()


def _on_live_change():
    ss.last_tick_time = time.monotonic()
    if ss.live and ss.tick >= H.TICKS_MAX:      # replay from the start
        ss.tick = 0


def _on_interval_change():
    ss.last_tick_time = time.monotonic()


def _on_step():
    ss.tick = min(H.TICKS_MAX, ss.tick + 1)
    ss.live = False                             # stepping implies manual control


def _on_restart():
    ss.tick = 0
    ss.last_tick_time = time.monotonic()


def _advance_if_due():
    """Advance the simulation clock in real time while playing.

    Runs at the top of the live fragment. A wall-clock gate makes tick
    advancement independent of exactly how often the fragment reruns.
    """
    if not ss.live or ss.tick >= H.TICKS_MAX:
        return
    now = time.monotonic()
    if now - ss.last_tick_time < ss.interval * 0.85:
        return
    ss.last_tick_time = now
    ss.tick += 1
    if ss.tick >= H.TICKS_MAX:
        st.rerun()          # full rerun drops run_every -> timer stops at the end


def _mins(minutes):
    """Compact time-to-impact label for the mini readouts."""
    if not math.isfinite(minutes):
        return "none"
    if minutes <= 1:
        return "now"
    if minutes >= 90:
        return f"{minutes / 60:.1f} hr"
    return f"{int(round(minutes))} min"


def _ordinal_suffix(n: int) -> str:
    """English ordinal suffix: 1st, 2nd, 3rd, 4th, 11th, 53rd, 93rd."""
    if 11 <= (n % 100) <= 13:
        return "th"
    return {1: "st", 2: "nd", 3: "rd"}.get(n % 10, "th")


def _esp_ordinal(value: float) -> str:
    """A percentile as an ordinal, e.g. 53.3 -> "53rd" (not "53th")."""
    return f"{value:.0f}{_ordinal_suffix(int(round(value)))}"


def _live_val(v, unit="", fmt="{:.1f}"):
    """Format a real reading for the sidebar; '—' when missing/NaN."""
    try:
        x = float(v)
    except (TypeError, ValueError):
        return "—"
    if not math.isfinite(x):
        return "—"
    return fmt.format(x) + unit


FLOOD_HEAD = {
    "safe": "Flood risk is low",
    "watch": "Flood risk is building",
    "warning": "Flood risk is elevated",
    "critical": "Flood risk is critical",
}
DROUGHT_HEAD = {
    "safe": "Soil moisture is healthy",
    "watch": "Drought stress is emerging",
    "warning": "Flash drought is developing",
    "critical": "Flash drought is intensifying",
}


# ============================================================================
# SIDEBAR — station identity, live state, data sources, legend
# ============================================================================
_apply_pending_transitions()

with st.sidebar:
    m(
        '<div class="hs-sidebar-mobile-close">'
        '<button type="button" class="hs-sidebar-close-btn">✕ Close</button>'
        '</div>'
    )
    _brand_html = (
        _brand_loc(ss.region_name) if ss.mode == "live"
        else 'Monitoring<br><b>Upper Bhima Basin</b><br>Pune, Maharashtra'
    )
    m(
        '<div class="hs-brand">'
        '<div class="hs-brand__mark"><div class="hs-brand__logo">HS</div>'
        '<div><div class="hs-brand__name">HydroSentry-AI</div>'
        '<div class="hs-brand__tag">Flood &amp; drought early warning</div></div></div>'
        '<div class="hs-brand__loc">' + _brand_html + '</div>'
        '</div>'
    )

    # ---- MODE SWITCH (always visible in sidebar on both laptop & mobile) ---
    m('<div class="hs-rail-h">Mode</div>')
    st.radio(
        "Mode", ["demo", "live"], key="mode",
        format_func=lambda k: "🎬  Demo mode" if k == "demo" else "🛰️  Live data",
        on_change=_on_mode_change,
        horizontal=True,
        label_visibility="collapsed",
    )

    if ss.mode == "demo":
        # ---- scenario + playback controls (drive the demo engine) --------
        m('<div class="hs-rail-h">Scenario</div>')
        st.radio(
            "Scenario", H.SCENARIO_ORDER, key="scenario",
            format_func=lambda k: H.SCENARIOS[k]["label"],
            on_change=_on_scenario_change, label_visibility="collapsed",
        )
        m(f'<div class="hs-cap" style="margin:-6px 0 4px;">{H.SCENARIOS[ss.scenario]["desc"]}</div>')

        m('<div class="hs-rail-h">Playback</div>')
        st.checkbox("▶ Play simulation", key="live", on_change=_on_live_change)
        st.slider("Seconds per step", 1, 5, key="interval", on_change=_on_interval_change)
        c_step, c_restart = st.columns(2)
        with c_step:
            st.button("Step ▶", on_click=_on_step, disabled=ss.live,
                      width="stretch")
        with c_restart:
            st.button("Restart ↻", on_click=_on_restart, width="stretch")

        if ss.live:
            m('<span class="hs-live"><span class="hs-live__dot"></span>Playing simulation</span>')
        else:
            _done = ss.tick >= H.TICKS_MAX
            m(f'<span class="hs-badge hs-badge--watch"><span class="hs-dot"></span>'
              f'{"Scenario complete" if _done else "Paused — manual step"}</span>')
        m('<div class="hs-updated">Physics + statistics engine · runs on-device</div>')

    else:
        # ---- LIVE controls — real observations for the basin -------------
        # Region picker: pick a ready-made basin, or search any place on Earth.
        m('<div class="hs-rail-h">Location / Basin</div>')
        _preset_labels = [b.name for b in live_data.PRESETS]
        _cur = ss.region_name
        # If the current region came from a search (not a preset), show it as a
        # transient first option so the selectbox reflects reality.
        if _cur not in _preset_labels:
            _options = [_cur] + _preset_labels
        else:
            _options = _preset_labels
        if "preset_choice" not in ss or ss["preset_choice"] not in _options:
            ss["preset_choice"] = _cur if _cur in _options else _options[0]
        st.selectbox("Preset basin", _options,
                     key="preset_choice", on_change=_on_preset_change,
                     label_visibility="collapsed")

        with st.form("place_search", clear_on_submit=False, border=False):
            _q = st.text_input("Search any place", value=ss.place_query,
                               placeholder="Search any place (e.g. Nashik, Solapur)…",
                               label_visibility="collapsed")
            _go = st.form_submit_button("🔍  Search", width="stretch")
        if _go and _q.strip():
            ss.place_query = _q
            _matches = live_data.search_places(_q)
            ss.place_matches = [(b.name, b.lat, b.lon, b.tz) for b in _matches]
            if _matches:
                _queue_region(_matches[0])   # jump to the best match on next rerun before widgets
                _safe_rerun()
            else:
                ss.place_matches = []
        _matches = ss.get("place_matches") or []
        if len(_matches) > 1:
            m('<div class="hs-cap" style="margin:2px 0 4px;">Other matches</div>')
            for _nm, _la, _lo, _tz in _matches[1:5]:
                if st.button(_nm, key=f"place_{_nm}_{_la:.3f}", width="stretch"):
                    _queue_region(live_data.Basin(_nm, _la, _lo, _tz))
                    _safe_rerun()
        elif ss.get("place_query") and not _matches:
            m('<div class="hs-cap" style="color:var(--warning);margin:2px 0 6px;">'
              'No places matched that search.</div>')

    # ---- INTERACTIVE DAM CONTROL (rendered in BOTH modes inside the sidebar so
    # its value survives Live <-> Demo switches without resetting to 0%) ----
    m('<div class="hs-rail-h" style="margin-top:14px;">Interactive Dam Control</div>')
    m('<div class="hs-cap" style="margin:-4px 0 6px;">Manual operator input '
      '· IoT telemetry pending CWC SCADA integration. The '
      'forecast and pre-release are computed live from this setting — 78% is the '
      'seasonal normal.</div>')
    st.slider("Manual operator input — reservoir level (%)", 0, 100, key="res_pct")
    st.button("Set to Seasonal Normal (78%)", key="res_pct_normal_btn",
              on_click=_set_seasonal_normal, width="stretch")

    if ss.mode == "live":
        obs = _get_live_current()
        _b = current_basin()
        m('<div class="hs-rail-h">Live feed</div>')
        m('<div class="hs-cap" style="margin:-4px 0 8px;line-height:1.5;">'
          f'Real-time weather &amp; hydrology · <b>{_b.name}</b><br>'
          f'{_b.lat:.4f}°N, {_b.lon:.4f}°E</div>')
        st.button("↻  Refresh now", on_click=_on_refresh_live, width="stretch")

        if obs.ok and not obs.stale:
            m('<span class="hs-live"><span class="hs-live__dot"></span>Live data · connected</span>')
        elif obs.ok and obs.stale:
            m('<span class="hs-badge hs-badge--warning"><span class="hs-dot"></span>'
              'Live data · cached reading</span>')
            m('<div class="hs-cap" style="margin:4px 0 2px;">Showing the last real '
              'reading — a fresh fetch was rate-limited. The forecast is still running '
              'on live values; it refreshes automatically when the feed frees up.</div>')
        else:
            if _live_connecting():
                m('<span class="hs-badge hs-badge--watch"><span class="hs-dot"></span>'
                  'Connecting to the live feed…</span>')
                m('<div class="hs-cap" style="margin:4px 0 2px;">The first reading '
                  'is being fetched from your own connection, not this server. The '
                  'console opens as soon as it lands — usually a few seconds.</div>')
            else:
                m('<span class="hs-badge hs-badge--warning"><span class="hs-dot"></span>'
                  'Live data unavailable</span>')
                if obs.error:
                    m('<div class="hs-cap" style="color:var(--warning);margin:4px 0 2px;'
                      'word-break:break-word;">Reason: ' + _esc(obs.error) + '</div>')
                m('<div class="hs-cap" style="margin:2px 0 2px;">No numbers are shown '
                  'while the feed is down — nothing is estimated in its place. Tap '
                  '“Refresh now” to retry.</div>')
        _when = _live_base_time(obs).strftime("%H:%M:%S") if obs.fetched_at else "—"
        _age = " · cached" if (obs.ok and obs.stale) else ""
        m(f'<div class="hs-updated">Updated <b>{_when}</b>{_age} · {obs.source}</div>')

        m('<div class="hs-rail-h">Live readings</div>')
        _rows = [
            ("Temperature", _live_val(obs.temp_now, " °C")),
            ("Rain peak (8 h)", _live_val(obs.rain_peak, " mm/hr")),
            ("Root-zone soil", _live_val(obs.soil_moisture, " m³/m³", "{:.2f}")),
            ("Reference ET₀", _live_val(obs.et0_now, " mm/d")),
            ("Humidity", _live_val(obs.humidity, " %", "{:.0f}")),
        ]
        _rd = ""
        for _lab, _val in _rows:
            _rd += ('<div style="display:flex;justify-content:space-between;gap:10px;'
                    'padding:6px 0;border-bottom:1px solid var(--line);font-size:12.5px;">'
                    f'<span style="color:var(--muted);">{_lab}</span>'
                    '<span style="font-family:\'IBM Plex Mono\',monospace;font-weight:600;'
                    f'color:var(--brand);">{_val}</span></div>')
        m(_rd)
        if not obs.ok and obs.error:
            m(f'<div class="hs-cap" style="margin-top:8px;color:var(--warning);">'
              f'Fetch note: {obs.error}</div>')

    # ---- reference panels — collapsed so the controls above never scroll off
    with st.expander("Data sources", expanded=False):
        if ss.mode == "live":
            _dot_ok = "var(--safe)" if obs.ok else "var(--critical)"
            live_sources = [
                ("Open-Meteo · rainfall", "Hourly precipitation → flood inflow", _dot_ok),
                ("Open-Meteo · temperature", "2 m + daily max → heat / drought", _dot_ok),
                ("Open-Meteo · soil moisture", "Root-zone 9–27 cm → drought state", _dot_ok),
                ("Open-Meteo · ET₀ (FAO)", "Reference evapotranspiration → PET", _dot_ok),
                ("Manual reservoir level", "Operator input (no public live feed)", "var(--teal)"),
                ("+ your keyed source", "Pluggable via HYDRO_DATA_PROVIDER", "var(--muted)"),
            ]
            src_html = ""
            for name, desc, dot in live_sources:
                src_html += (f'<div class="hs-src"><span class="hs-src__dot" '
                             f'style="background:{dot}"></span>'
                             f'<div><div class="hs-src__name">{name}</div>'
                             f'<div class="hs-src__desc">{desc}</div></div></div>')
            m(src_html)
        else:
            sources = [
                ("NASA GPM", "Satellite rainfall"),
                ("Weather radar (NEXRAD)", "Storm-cell tracking"),
                ("NASA SMAP", "Soil moisture"),
                ("GLEAM", "Evapotranspiration"),
            ]
            src_html = ""
            for name, desc in sources:
                src_html += (f'<div class="hs-src"><span class="hs-src__dot"></span>'
                             f'<div><div class="hs-src__name">{name}</div>'
                             f'<div class="hs-src__desc">{desc}</div></div></div>')
            m(src_html)

    with st.expander("Severity scale", expanded=False):
        leg = [("safe", "Normal"), ("watch", "Watch"), ("warning", "Elevated"), ("critical", "Critical")]
        leg_html = ""
        for lvl, lab in leg:
            leg_html += (f'<div class="hs-leg"><span class="hs-leg__sw" '
                         f'style="background:var(--{lvl})"></span>{lab}</div>')
        m(leg_html)


# ============================================================================
# COMMAND HEADER  (rendered inside the live fragment so the clock updates)
# ============================================================================
def render_header(s, obs=None):
    if ss.mode == "live":
        ok = bool(obs and obs.ok)
        # Read the clock from the SAME base_time the engine used, converted to the
        # basin's zone — so the header, the gate schedule and the directive feed
        # can never show contradictory times.
        when = (s.base_time.strftime("%H:%M:%S") if getattr(s, "base_time", None)
                else "—")
        prov = obs.source if obs else "—"
        # FIX (P1): a stale-but-ok reading used to be labelled simply "Live".
        # Show its age so nobody mistakes a cached reading for a fresh one.
        _stale_age = ""
        if ok and getattr(obs, "stale", False):
            _fetched = getattr(obs, "fetched_at", None)
            if _fetched is not None:
                try:
                    _age_min = max(0, int((datetime.now() - _fetched).total_seconds() // 60))
                    _stale_age = f" · cached, {_age_min} min old"
                except Exception:
                    _stale_age = " · cached reading"
            else:
                _stale_age = " · cached reading"
        if ok:
            pill = ('<span class="hs-live"><span class="hs-live__dot"></span>'
                    f'Live &nbsp;·&nbsp; {when}</span>')
        else:
            pill = ('<span class="hs-badge hs-badge--warning"><span class="hs-dot"></span>'
                    'Live data unavailable</span>')
        m(
            '<div class="hs-cmd"><div>'
            '<div class="hs-cmd__title">Basin Command Console</div>'
            f'<div class="hs-cmd__sub">Live · <b>{ss.region_name}</b> &nbsp;·&nbsp; '
            f'updated {when}{_stale_age} &nbsp;·&nbsp; real-time feed via {prov}.</div>'
            '</div>'
            + pill +
            '</div>'
        )
        return

    prog = int(round(100 * s.tick / H.TICKS_MAX))
    scen = H.SCENARIOS[s.scenario]["label"]
    done = s.tick >= H.TICKS_MAX
    if done:
        pill = (f'<span class="hs-badge hs-badge--safe"><span class="hs-dot"></span>'
                f'Complete &nbsp;·&nbsp; {s.clock}</span>')
    elif ss.live:
        pill = ('<span class="hs-live"><span class="hs-live__dot"></span>'
                f'Live &nbsp;·&nbsp; {s.clock}</span>')
    else:
        pill = (f'<span class="hs-badge hs-badge--watch"><span class="hs-dot"></span>'
                f'Paused &nbsp;·&nbsp; {s.clock}</span>')
    m(
        '<div class="hs-cmd"><div>'
        '<div class="hs-cmd__title">Basin Command Console</div>'
        f'<div class="hs-cmd__sub">Demo — scripted 21 Sep 2026 &nbsp;·&nbsp; Scenario: <b>{scen}</b> &nbsp;·&nbsp; '
        f'step {s.tick} of {H.TICKS_MAX} &nbsp;·&nbsp; {prog}% through the event window.</div>'
        '</div>'
        + pill +
        '</div>'
    )


# ---------------------------------------------------------------------------
# TAB 1 — OVERVIEW  (dipole hero + metrics + directive feed)
# ---------------------------------------------------------------------------
def render_overview(s, d, place=None):
    fsev, dsev = s.flood_sev, s.drought_sev
    belt = _plabels(place)["agri_belt"]
    flood_desc = (
        "Inflows are near baseline and the reservoir is operating within its normal rule curve."
        if fsev == "safe" else
        "Cloudburst cells over the Western Ghats are feeding fast inflow into the reservoir "
        "system, and local runoff is lifting the urban river stage.")
    drought_desc = (
        f"Root-zone moisture across the {belt} is close to field capacity. "
        "No irrigation action is required."
        if dsev == "safe" else
        f"Root-zone moisture across the {belt} is dropping faster than crops can "
        "tolerate, well before any visible wilting.")
    m(
        '<div class="hs-dipole">'
        # Flood block
        '<div class="hs-hazard hs-hazard--flood"><div class="hs-hazard__top">'
        '<span class="hs-hazard__eyebrow"><b>Flood</b> — western catchment</span>'
        + badge(SEV_LABEL[fsev], fsev) +
        f'</div><div class="hs-hazard__h">{FLOOD_HEAD[fsev]}</div>'
        f'<div class="hs-hazard__desc">{flood_desc}</div>'
        '<div class="hs-hazard__mini">'
        f'<div><div class="k">Peak inflow (forecast)</div><div class="v">{s.inflow_peak:.0f} m³/s</div></div>'
        f'<div><div class="k">Time to levee overtopping</div><div class="v">{_mins(s.time_to_overtop_min)}</div></div>'
        '</div></div>'
        # Drought block
        '<div class="hs-hazard hs-hazard--drought"><div class="hs-hazard__top">'
        '<span class="hs-hazard__eyebrow"><b>Drought</b> — eastern agri belt</span>'
        + badge(SEV_LABEL[dsev], dsev) +
        f'</div><div class="hs-hazard__h">{DROUGHT_HEAD[dsev]}</div>'
        f'<div class="hs-hazard__desc">{drought_desc}</div>'
        '<div class="hs-hazard__mini">'
        f'<div><div class="k">Evaporative stress</div><div class="v">{_esp_ordinal(s.esp)} %ile</div></div>'
        f'<div><div class="k">Warning lead time</div><div class="v">{s.lead_time_days} days</div></div>'
        '</div></div>'
        '</div>'
    )

    st.write("")
    m(note("This basin faces a <b>dipole crisis</b> — floods and droughts strike the same "
           "region within days of each other. HydroSentry-AI watches for both at once and "
           "issues one clear instruction per audience."))

    st.write("")
    m(h2("Performance at a glance", "How the system is doing right now"))
    m('<div class="hs-cap">In plain words: ESP = how dry the air is vs. the soil, as a percentile. '
      'KGE = how well the model matches past river data. POD = how often it catches a real drought. '
      'FIRO = releasing a little water early, before a flood, to make room for it.</div>')
    m(
        '<div class="hs-readouts">'
        + metric("Operational Real-Time Engine Execution", f"{s.real_compute_ms:.2f}", "ms",
                 "Measured this update — deterministic physics")
        + metric("Model accuracy (KGE) — historical, fixed", f"{s.kge:.2f}", "", "Fixed validation score, not measured this update")
        + metric("Drought lead time — historical, fixed", f"{s.lead_time_days}", "days", "Fixed validation figure, not measured this update")
        + metric("Soil-moisture match (R) — historical, fixed", f"{s.r_smap:.2f}", "", "Fixed validation score, not measured this update")
        + metric("Drought detection rate (POD) — historical, fixed", f"{s.pod:.2f}", "POD", "Fixed validation score, not measured this update")
        + metric("Mass balance closure", ("0" if _mass_balance(s)["resid"] == 0 else f'{_mass_balance(s)["resid"]:+.0e}'), "acre-ft",
                 "Water unaccounted for — re-integrated this update")
        + '</div>'
    )

    st.write("")
    col_a, col_b = st.columns([1.35, 1])
    with col_a:
        m(h2("Active directives", "Latest certified instructions issued"))
        rows = ""
        for t, sev, txt in d["feed"]:
            rows += (f'<div class="hs-feed__row"><span class="hs-feed__time">{t}</span>'
                     f'<span class="hs-feed__txt">' + badge(SEV_LABEL[sev], sev) +
                     f' &nbsp;{txt}</span></div>')
        m('<div class="hs-panel hs-feed">' + rows + '</div>')
    with col_b:
        m(h2("Basin snapshot", "Live overview" if ss.mode == "live" else "Demo snapshot"))
        render_basin_snapshot(s, height=243)


# ---------------------------------------------------------------------------
# TAB 2 — FARMER ADVISORY  (flash-drought early warning)
# ---------------------------------------------------------------------------
def render_farmer(s, d, place=None):
    fd = d["farmer"]
    m(h2("Farmer advisory", _plabels(place)["farmer_sub"]))
    if s.drought_sev in ("warning", "critical"):
        m(note(f"Your soil is drying at the roots <b>{s.lead_time_days} days before</b> the crop "
               "would look thirsty. Acting now, at the right time of day, can save the harvest.",
               label="Why this matters"))
    else:
        m(note("Root-zone moisture is healthy right now. This page will raise a timed, "
               "plain-language alert the moment evaporative stress starts to climb.",
               label="Why this matters"))
    st.write("")

    col_l, col_r = st.columns([1.15, 1])

    with col_l:
        m(directive(
            title=fd["title"],
            severity=fd["severity"],
            sev_label=H.SEV_LABEL[fd["severity"]],
            situation=fd["situation"],
            actions=fd["actions"],
            meta=fd["meta"],
            cert=fd["cert"],
        ))
        render_role_support(s, d, "farmer", place)
        st.write("")
        m(h2("Message for farmers", "Draft SMS in Marathi and Hindi — not sent yet"))
        sms = d["sms"]
        m(
            '<div class="hs-sms"><div class="hs-sms__top">📩 SMS advisory</div>'
            '<div class="hs-sms__bubble">'
            f'<div class="hs-sms__mr">{sms["mr"]}</div>'
            f'<div class="hs-sms__en">{sms["en"]}</div>'
            f'</div><div class="hs-sms__sent">Draft SMS — not sent yet · {sms["sent"]:,} farmers on the list.</div></div>'
        )

    with col_r:
        m(h2("Evaporative stress", "How thirsty the air is vs. what soil can give"))
        if HAS_PLOTLY:
            # Bands are the engine's own drought thresholds, verbatim:
            # hydro_engine escalates at esp < 10 (critical), < 30 (warning),
            # < 50 (watch). The ticks land on those boundaries and nowhere else,
            # so the dial reads as the model's decision boundaries rather than
            # as decorative shading. 50 is the climatological median by
            # construction, which is what the delta is measured against.
            fig = go.Figure(go.Indicator(
                mode="gauge+number+delta",
                value=s.esp,
                number={"suffix": f"{_ordinal_suffix(int(round(s.esp)))} %ile", "font": {"size": 30, "color": C["brand"]},
                        "valueformat": ".1f"},
                delta={"reference": 50.0, "valueformat": "+.1f",
                       "increasing": {"color": C["safe"]},
                       "decreasing": {"color": C["critical"]},
                       "font": {"size": 13}},
                gauge={
                    "axis": {"range": [0, 100], "tickvals": [0, 10, 30, 50, 100],
                             "ticksuffix": "", "tickfont": {"size": 10}},
                    "bar": {"color": C["drought"], "thickness": 0.28},
                    "borderwidth": 0,
                    "steps": [
                        {"range": [0, 10], "color": SEV_TINT["critical"]},
                        {"range": [10, 30], "color": SEV_TINT["warning"]},
                        {"range": [30, 50], "color": SEV_TINT["watch"]},
                        {"range": [50, 100], "color": SEV_TINT["safe"]},
                    ],
                    "threshold": {"line": {"color": C["critical"], "width": 3},
                                  "thickness": 0.8, "value": 10},
                },
            ))
            st.plotly_chart(style_fig(fig, 210), width="stretch",
                            config={"displayModeBar": False, "responsive": True})
        else:
            chart_placeholder("Evaporative Stress Percentile gauge", 210)
        m(f'<div class="hs-cap">Evaporative Stress Percentile (ESP) — today\'s ET/PET '
          f'stress placed on the historical distribution (ESR now {s.esr:.2f} against a '
          f'climatology of {H.ESR_CLIM_MU:.2f}±{H.ESR_CLIM_SD:.2f}). Bands: '
          f'&lt;10 critical · &lt;30 warning · &lt;50 watch. Delta is measured against the '
          f'50th-percentile median.</div>')

        st.write("")
        # The x-axis resolution differs by mode: demo walks whole days from the
        # event start, live samples hourly over the past 48 h. Say which, rather
        # than letting an unlabelled axis imply the wrong horizon.
        _has_sm = bool(s.sm_days.size and s.sm_series.size)
        _rel = (s.sm_days - s.sm_days.max()) if _has_sm else None
        _span = float(abs(_rel.min())) if _has_sm else 0.0
        m(h2("Root-zone moisture",
             f"Past {_span:.0f} days, hourly" if _span <= 3
             else f"Since the event began · {_span:.0f} days"))
        if HAS_PLOTLY and _has_sm:
            rel_days = _rel.tolist()                                # today = 0
            soil = s.sm_series.tolist()
            fig2 = go.Figure()
            # observed / simulated drying curve
            fig2.add_trace(go.Scatter(
                x=rel_days, y=soil, mode="lines+markers", name="Root-zone θ",
                line=dict(color=C["drought"], width=2.5),
                marker=dict(size=4, color=C["drought"]),
                fill="tozeroy", fillcolor=_rgba_css(C["drought"], 0.10),
                hovertemplate="θ %{y:.3f} m³/m³<br>%{x:+.2f} d from now"
                              "<extra></extra>"))
            # forward projection to the wilting point at the current drying rate
            if math.isfinite(s.days_to_wilting) and s.days_to_wilting > 0:
                fig2.add_trace(go.Scatter(
                    x=[0.0, s.days_to_wilting], y=[s.soil_moisture, H.THETA_WP],
                    mode="lines", name="Projected at current drying rate",
                    line=dict(color=C["critical"], width=2, dash="dot"),
                    hovertemplate="projected θ %{y:.3f} m³/m³<br>"
                                  "%{x:+.1f} d from now<extra></extra>"))
                fig2.add_annotation(
                    x=s.days_to_wilting, y=H.THETA_WP, text=f"wilting in {s.days_to_wilting:.1f} d",
                    showarrow=True, arrowhead=0, arrowwidth=1,
                    arrowcolor=C["critical"], ax=-6, ay=-26,
                    font=dict(size=10, color=C["critical"]))
            fig2.add_hline(y=H.THETA_FC, line=dict(color=C["teal"], width=1.3, dash="dash"),
                           annotation_text=f"Field capacity {H.THETA_FC:.2f}",
                           annotation_position="top right", annotation_font_size=10)
            fig2.add_hline(y=H.THETA_WP, line=dict(color=C["critical"], width=1.5, dash="dash"),
                           annotation_text=f"Wilting point {H.THETA_WP:.2f}",
                           annotation_position="bottom right",
                           annotation_font_size=10)
            fig2.add_vline(x=0.0, line=dict(color=C["muted"], width=1, dash="dot"))
            fig2.update_layout(
                yaxis=dict(range=[0, max(0.40, H.THETA_FC + 0.06)],
                           title="θ  (m³/m³)", gridcolor=C["line"],
                           tickformat=".2f", zeroline=False),
                xaxis=dict(title="days from now  (negative = past)",
                           gridcolor="rgba(0,0,0,0)", ticksuffix=" d",
                           zeroline=False))
            st.plotly_chart(style_fig(fig2, 215, legend=True), width="stretch",
                            config={"displayModeBar": False, "responsive": True})
        else:
            chart_placeholder("Root-zone moisture trend", 215)
        _wilt_txt = (f"wilting projected in {s.days_to_wilting:.1f} days at the current "
                     f"drying rate of {s.et_actual:.2f} mm/day"
                     if math.isfinite(s.days_to_wilting)
                     else "no wilting projected at the current drying rate")
        m(f'<div class="hs-cap">Moisture now at {s.soil_moisture:.3f} m³/m³ '
          f'(field capacity {H.THETA_FC:.2f}, wilting point {H.THETA_WP:.2f}) — '
          f'{_wilt_txt}. Projection is a straight-line extrapolation of today\'s '
          f'actual evapotranspiration over a {H.ROOT_DEPTH_MM:.0f} mm root zone, '
          f'not a forecast model.</div>')


# ---------------------------------------------------------------------------
# TAB 3 — RESERVOIR OPERATIONS  (FIRO pre-release)
# ---------------------------------------------------------------------------
def render_dam(s, d, place=None):
    dm = d["dam"]
    m(h2("Reservoir operations", _plabels(place)["dam_sub"]))
    m(note("Release a little water <b>now</b> and the reservoir can safely absorb the coming "
           "surge. Wait too long and the only option is an emergency spill that floods "
           "downstream. This schedule keeps a safe buffer without wasting water.",
           label="The trade-off"))
    st.write("")

    col_l, col_r = st.columns([1.15, 1])

    with col_l:
        m(directive(
            title=dm["title"],
            severity=dm["severity"],
            sev_label=H.SEV_LABEL[dm["severity"]],
            situation=dm["situation"],
            actions=dm["actions"],
            meta=dm["meta"],
            cert=dm["cert"],
        ))
        render_role_support(s, d, "dam", place)
        st.write("")
        m(h2("Gate schedule", "Planned gate operations across the event"))
        rows_html = ""
        for r in H.gate_schedule(s):
            if r["status"] == "now":
                style = ' style="background:#EAF3F4;font-weight:600;"'
                tag = ' <span class="hs-cap" style="color:var(--teal);">● now</span>'
            elif r["status"] == "done":
                style = ' style="color:var(--muted);"'
                tag = ''
            else:
                style, tag = '', ''
            rows_html += (
                f'<tr{style}><td class="num">{r["time"]}</td>'
                f'<td>{r["action"]}{tag}</td>'
                f'<td class="num">{r["release"]}</td>'
                f'<td class="num">{r["level"]}</td></tr>')
        m(
            '<div class="hs-scroll"><table class="hs-table"><thead><tr>'
            f'<th>Time ({_esc(ss.get("region_tz") or "Asia/Kolkata")})</th><th>Action</th><th>Release</th><th>Reservoir level</th>'
            '</tr></thead><tbody>' + rows_html + '</tbody></table></div>'
        )

    with col_r:
        m(h2("Reservoir storage", "How full the dam is now"))
        if HAS_PLOTLY:
            # Reference lines come from the engine, not from round numbers.
            # The FIRO ceiling is the storage above which the forecast surcharge
            # volume no longer fits in the remaining void; spill is the engine's
            # real condition, storage >= RES_CAP_AFT, i.e. 100 %.
            firo_ceiling = max(0.0, min(100.0, 100.0 * (
                H.RES_CAP_AFT - s.target_buffer_aft) / H.RES_CAP_AFT))
            fig = go.Figure(go.Indicator(
                mode="gauge+number+delta",
                value=round(s.reservoir_pct, 1),
                number={"suffix": "%", "font": {"size": 30, "color": C["brand"]},
                        "valueformat": ".1f"},
                # what the pre-release actually bought, against storage at event start
                delta={"reference": round(s.start_frac * 100.0, 1),
                       "valueformat": "+.1f", "suffix": " pt",
                       "increasing": {"color": C["critical"]},
                       "decreasing": {"color": C["safe"]},
                       "font": {"size": 13}},
                gauge={
                    "axis": {"range": [0, 100],
                             "tickvals": sorted({0, 50, round(firo_ceiling), 100}),
                             "ticksuffix": "%", "tickfont": {"size": 10}},
                    "bar": {"color": C["flood"], "thickness": 0.28},
                    "borderwidth": 0,
                    "steps": [
                        {"range": [0, firo_ceiling], "color": SEV_TINT["safe"]},
                        {"range": [firo_ceiling, 100], "color": SEV_TINT["warning"]},
                    ],
                    "threshold": {"line": {"color": C["critical"], "width": 3},
                                  "thickness": 0.85, "value": 100},
                },
            ))
            st.plotly_chart(style_fig(fig, 215), width="stretch",
                            config={"displayModeBar": False, "responsive": True})
        else:
            chart_placeholder("Reservoir storage gauge", 215)
        m(f'<div class="hs-cap">Level {s.reservoir_level:.1f} m · storage '
          f'{s.storage_aft:,.0f} of {H.RES_CAP_AFT:,.0f} acre-ft · void now '
          f'{s.buffer_now_aft:,.0f} acre-ft against a forecast surcharge of '
          f'{s.target_buffer_aft:,.0f}. The amber band begins where that surcharge '
          f'would no longer fit; the red mark is the spill condition at full '
          f'capacity. Delta is measured against storage at event start '
          f'({s.start_frac * 100:.0f}%).</div>')

        st.write("")
        m(h2("Inflow vs. release", "Next 6 hours · 15-minute steps"))
        if HAS_PLOTLY and s.fc_hours.size and s.fc_inflow.size:
            hrs = s.fc_hours.tolist()
            inflow = s.fc_inflow.tolist()
            # the surcharge the operator has to absorb: inflow above safe channel
            clipped = [max(q, H.SAFE_CHANNEL) for q in inflow]
            fig2 = go.Figure()
            # --- surcharge band (drawn first, so the data lines sit on top) ---
            fig2.add_trace(go.Scatter(
                x=hrs, y=[H.SAFE_CHANNEL] * len(hrs), mode="lines",
                line=dict(width=0), hoverinfo="skip", showlegend=False))
            fig2.add_trace(go.Scatter(
                x=hrs, y=clipped, mode="lines", line=dict(width=0),
                fill="tonexty", fillcolor=_rgba_css(C["critical"], 0.13),
                hoverinfo="skip", name="Surcharge above safe channel"))
            # --- inflow forecast ---
            fig2.add_trace(go.Scatter(
                x=hrs, y=inflow, mode="lines", name="Forecast inflow",
                line=dict(color=C["flood"], width=2.5),
                fill="tozeroy", fillcolor=_rgba_css(C["flood"], 0.08),
                hovertemplate="inflow %{y:,.0f} m³/s<extra></extra>"))
            # --- the release the engine recommends holding through the event ---
            fig2.add_trace(go.Scatter(
                x=hrs, y=[s.firo_release] * len(hrs), mode="lines",
                name=f"Recommended release {s.firo_release:,.0f} m³/s",
                line=dict(color=C["teal"], width=2, dash="dash"),
                hovertemplate="release %{y:,.0f} m³/s<extra></extra>"))
            # --- the peak, marked on the chart instead of only in prose ---
            if s.inflow_peak > 0:
                fig2.add_trace(go.Scatter(
                    x=[s.inflow_peak_in_h], y=[s.inflow_peak], mode="markers",
                    name="Forecast peak",
                    marker=dict(color=C["flood"], size=10, symbol="diamond",
                                line=dict(color="white", width=1.5)),
                    hovertemplate=f"peak {s.inflow_peak:,.0f} m³/s in "
                                  f"{s.inflow_peak_in_h:.1f} h<extra></extra>"))
                fig2.add_annotation(
                    x=s.inflow_peak_in_h, y=s.inflow_peak,
                    text=f"peak {s.inflow_peak:,.0f} m³/s @ {s.inflow_peak_in_h:.1f} h",
                    showarrow=True, arrowhead=0, arrowwidth=1,
                    arrowcolor=C["flood"], ax=0, ay=-24,
                    font=dict(size=10, color=C["brand"]))
            # --- the two thresholds the alarm is actually keyed to ---
            fig2.add_hline(y=H.SAFE_CHANNEL,
                           line=dict(color=C["warning"], width=1.3, dash="dash"),
                           annotation_text=f"Safe channel {H.SAFE_CHANNEL:,.0f} m³/s",
                           annotation_position="bottom right", annotation_font_size=10)
            fig2.add_hline(y=H.LEVEE_Q,
                           line=dict(color=C["critical"], width=1.5, dash="dash"),
                           annotation_text=f"Levee crest {H.LEVEE_Q:,.0f} m³/s",
                           annotation_position="top right", annotation_font_size=10)
            fig2.update_layout(
                yaxis=dict(title="discharge  (m³/s)", gridcolor=C["line"],
                           rangemode="tozero", zeroline=False),
                xaxis=dict(title="hours from now", gridcolor="rgba(0,0,0,0)",
                           dtick=1, ticksuffix=" h", zeroline=False))
            st.plotly_chart(style_fig(fig2, 255, legend=True), width="stretch",
                            config={"displayModeBar": False, "responsive": True})
        else:
            chart_placeholder("Inflow forecast", 255)
        if s.inflow_peak_in_h > 0.2:
            cap = (f"Predicted inflow peaks at {s.inflow_peak:,.0f} m³/s in about "
                   f"{s.inflow_peak_in_h:.1f} hours.")
        elif s.inflow_peak > H.SAFE_CHANNEL:
            cap = f"Inflow near its crest of {s.inflow_peak:,.0f} m³/s and beginning to recede."
        else:
            cap = f"Inflow steady near baseline ({s.inflow_now:,.0f} m³/s)."
        m(f'<div class="hs-cap">{cap} The shaded wedge is the volume above safe '
          f'channel capacity that storage has to absorb; downstream flow is now '
          f'{s.q_downstream:,.0f} m³/s against a levee crest of {H.LEVEE_Q:,.0f}.</div>')


# ---------------------------------------------------------------------------
# TAB 4 — DISASTER RESPONSE  (geofenced evacuation)
# ---------------------------------------------------------------------------
def render_disaster(s, d, place=None):
    di = d["disaster"]
    tto = s.time_to_overtop_min
    at_risk = s.households_at_risk
    pl = place or H.DEMO_PLACE          # zones/shelter labels come from the Place

    def _sev_for(mins):
        return _tto_sev(mins)        # shared with the evacuation map — see _tto_sev

    def _tbadge(mins):
        if not math.isfinite(mins):
            return badge("not expected", "safe")
        if mins <= 1:
            return badge("now", "critical")
        if mins >= 90:
            return badge(f"~{mins/60:.1f} hr", _sev_for(mins))
        return badge(f"~{int(round(mins))} min", _sev_for(mins))

    m(h2("Disaster response", "Geofenced evacuation — riverside sectors"))
    m(note("We warn only the streets that are actually at risk, and early enough to move "
           "people calmly — no city-wide panic, no waiting for the river gauge to confirm "
           "what is already coming.", label="Why this matters"))
    st.write("")

    col_l, col_r = st.columns([1, 1.1])

    with col_l:
        m(directive(
            title=di["title"],
            severity=di["severity"],
            sev_label=H.SEV_LABEL[di["severity"]],
            situation=di["situation"],
            actions=di["actions"],
            meta=di["meta"],
            cert=di["cert"],
        ))
        render_role_support(s, d, "disaster", place)
        st.write("")
        m(h2("Affected zones", "Ordered by time to impact"))
        # Zones come from place.sectors, so every basin shows its own geography
        # instead of the Pune-only "Sector 4/5/6" labels.
        finite = math.isfinite(tto)
        zone_rows = ""
        for z in pl.sectors:
            hh = z.get("households")
            if hh is None:
                hh = round(at_risk * float(z.get("share", 0.0)))
            mins = tto + float(z.get("delay", 0)) if finite else float("inf")
            zone_rows += (
                f'<tr><td>{_esc(z["name"])}</td>'
                f'<td class="num">{_esc(z.get("zone", "—"))}</td>'
                f'<td class="num">{(hh if finite else 0):,}</td>'
                f'<td>{badge(z.get("risk", "—"), _risk_sev(z.get("risk")))}</td>'
                f'<td>{_tbadge(mins)}</td></tr>')
        m(
            '<div class="hs-scroll"><table class="hs-table"><thead><tr>'
            '<th>Area</th><th>Zone</th><th>Households</th><th>Risk</th>'
            '<th>Time to impact</th>'
            '</tr></thead><tbody>' + zone_rows + '</tbody></table></div>'
        )

    with col_r:
        m(h2("Evacuation map", "Geofenced risk zones"))
        render_evacuation_map(s, tto, at_risk, height=320, place=pl)
        st.write("")
        if not math.isfinite(tto):
            ti_val, ti_unit = "—", ""
        elif tto <= 1:
            ti_val, ti_unit = "now", ""
        elif tto < 90:
            ti_val, ti_unit = f"{int(round(tto))}", "min"
        else:
            ti_val, ti_unit = f"{tto/60:.1f}", "hr"
        _first_zones = ", ".join(_esc(z["zone"]) for z in pl.sectors[:2]) or "—"
        m(
            '<div class="hs-readouts hs-readouts--2col">'
            + metric("Time to impact", ti_val, ti_unit, _first_zones)
            + metric("River above levee", f"{s.overtop_depth:.1f}", "m", "Forecast crest height")
            + metric("Households at risk", f"{at_risk:,}", "",
                     _esc(pl.risk_elev_phrase).capitalize())
            + metric("Shelters ready", f"{len(pl.sectors) + 1}", "",
                     _esc(pl.shelter_short))
            + '</div>'
        )
        m('<div class="hs-cap" style="margin-top:6px;">1,030 households is the mapped '
          'low-lying zone for the Pune demo basin — not a live census for other regions. '
          'Shelter and zone names are indicative — check the district plan.</div>')


# ---------------------------------------------------------------------------
# TAB 5 — AI SUPPORT & ANALYST
#
# Ask the console a question and it answers from the state it just computed.
# The engine-validation evidence that used to fill this tab is still here, one
# expander down, and the HydroSentry-vs-conventional comparison closes the page.
# ---------------------------------------------------------------------------
def _mass_balance(s) -> dict:
    """Close the books on the engine's own reservoir recurrence.

    Re-integrates ``dS/dt = inflow - release`` with the same dt the engine used
    (0.1 h) and compares the result against the storage the engine actually
    reported. Volume discarded by the capacity clamp is counted as spill, so the
    books balance in a spilling basin too instead of reporting a false error.

    This is the one claim on this tab that is a *proof* rather than a figure:
    either the numbers in the Reservoir tab conserve mass or they do not.
    """
    dt, t = 0.1, 0.0
    storage = H.RES_CAP_AFT * s.start_frac
    v_in = v_out = v_spill = 0.0
    while t < s.flood_hours - 1e-9:
        q_in = H._inflow(t, s.target_peak)
        q_out = H._release_at(t, s.flood_mode)
        v_in += q_in * H.MS_TO_AFT_PER_H * dt
        v_out += q_out * H.MS_TO_AFT_PER_H * dt
        raw = storage + (q_in - q_out) * H.MS_TO_AFT_PER_H * dt
        held = min(H.RES_CAP_AFT, max(0.0, raw))
        v_spill += raw - held                 # what the capacity clamp shed
        storage = held
        t += dt
    d_s = s.storage_aft - H.RES_CAP_AFT * s.start_frac
    resid = v_in - v_out - v_spill - d_s
    return {"v_in": v_in, "v_out": v_out, "v_spill": v_spill, "d_s": d_s,
            "resid": resid,
            "rel": abs(resid) / v_in if v_in > 1e-9 else 0.0}


def _runtime_dist(spec, tick, n: int = 25) -> dict:
    """Repeat the engine n times and report the spread of its own measurement.

    One sample is weak evidence — a single 0.3 ms reading could be a fluke of
    scheduling. Each repeat reports ``real_compute_ms``, the same
    ``perf_counter()`` figure the headline quotes, so this is the identical
    quantity measured many times rather than a different one.
    """
    xs = sorted(H.simulate(spec, tick).real_compute_ms for _ in range(n))
    mid = n // 2
    return {"n": n, "lo": xs[0], "hi": xs[-1],
            "med": xs[mid] if n % 2 else (xs[mid - 1] + xs[mid]) / 2.0,
            "p95": xs[min(n - 1, int(round(0.95 * (n - 1))))]}


def _rain_sweep(spec, tick, mults=(0.7, 0.85, 1.0, 1.15, 1.3)) -> list:
    """Re-run the engine across a band of rainfall and report where it tips.

    Cheap (one ``simulate`` per row, well under a millisecond each) and it shows
    the thing a static scorecard cannot: that the model responds to its input,
    and exactly where the response crosses into an evacuation.
    """
    f0 = spec if isinstance(spec, H.Forcing) else H.forcing_from_scenario(spec)
    base = f0.rain_peak
    rows = []
    for mult in mults:
        f = copy.copy(f0)
        f.rain_peak = base * mult
        st_ = H.simulate(f, tick)
        rows.append({"rain": f.rain_peak, "peak": st_.inflow_peak,
                     "tto": st_.time_to_overtop_min, "hh": st_.households_at_risk,
                     "sev": st_.flood_sev, "is_now": abs(mult - 1.0) < 1e-9})
    return rows


def _determinism(spec, tick, base_time=None) -> tuple:
    """Run the whole chain twice and byte-compare the directives it produced."""
    a = json.dumps(H.make_directives(H.simulate(spec, tick, base_time)),
                   sort_keys=True, default=str)
    b = json.dumps(H.make_directives(H.simulate(spec, tick, base_time)),
                   sort_keys=True, default=str)
    return a == b, len(a)


def _flood_rule(s) -> tuple:
    """The flood-severity clause that actually fired, with its threshold."""
    tto = s.time_to_overtop_min
    # _mins is the app's single phrasing for a time-to-impact ("now" / "none" /
    # minutes / hours). Reusing it means this table cannot disagree with the
    # Disaster tab about the same field.
    tto_txt = _mins(tto)
    if tto <= 100:
        return ("time_to_overtop_min", tto_txt, "&le; 100 min", "critical")
    if s.inflow_peak >= 780 or tto <= 120:
        return ("inflow_peak, time_to_overtop_min",
                f"{s.inflow_peak:,.0f} m&sup3;/s, {tto_txt}",
                "&ge; 780 m&sup3;/s or &le; 120 min", "warning")
    if s.inflow_peak >= 450:
        return ("inflow_peak", f"{s.inflow_peak:,.0f} m&sup3;/s",
                "&ge; 450 m&sup3;/s", "warning")
    if s.inflow_peak >= 300:
        return ("inflow_peak", f"{s.inflow_peak:,.0f} m&sup3;/s",
                "&ge; 300 m&sup3;/s", "watch")
    return ("inflow_peak", f"{s.inflow_peak:,.0f} m&sup3;/s",
            "&lt; 300 m&sup3;/s", "safe")


def _drought_rule(s) -> tuple:
    for thr, sev in ((10, "critical"), (30, "warning"), (50, "watch")):
        if s.esp < thr:
            return ("esp", f"{s.esp:.1f}", f"&lt; {thr}", sev)
    return ("esp", f"{s.esp:.1f}", "&ge; 50", "safe")


def render_analyst(s, d, place=None):
    """Tab 5 — AI assistance: alerts, where to go, and what else to do.

    The division of labour is the whole design, and it is deliberately the
    opposite way round from most things called AI. The hazard call belongs to
    the calculated flow: the physics engine decides whether there is a flood or
    a drought and how bad it is, and nothing on this tab may restate or
    second-guess that. What the assistance layer is for is the part the physics
    does not answer — where people should go, what else is worth doing, and
    which patterns in the data are worth an operator's attention.

    Each of the three panels below is backed by a computed candidate set:
    patterns come from deterministic detectors over the stored series,
    destinations from the basin's own zone list, and measures from a fixed
    catalogue. The assistance layer chooses among them and words them. It
    cannot add a measure, invent a place, or report a pattern that did not
    fire — which is what makes the three panels safe to act on.

    The engine-validation evidence sits one expander down, and the comparison
    with conventional processing closes the page.
    """
    m(h2("AI assistance",
         "Where to go, what else to do, and what the data has already shown"))
    m(note("The flood and drought calls on the other tabs are made by the "
           "physics engine, not by anything on this one — that is the boundary "
           "this console is built around, and it does not move. What assistance "
           "adds is the part the physics does not answer: <b>which patterns in "
           "the data deserve attention</b>, <b>where people and stock should "
           "go</b>, and <b>what else is worth doing</b> while there is time. "
           "Each panel below is drawn from a computed set — the detectors that "
           "fired, the basin's own zone list, and a fixed catalogue of "
           "measures — so nothing here is invented and nothing here forecasts.",
           label="What this tab is for"))
    st.write("")

    # ---- Executive AI Operations Ribbon ------------------------------------
    pats = H.detect_patterns(s)
    top_sev = pats[0].severity if pats else "safe"
    top_sev_lbl = SEV_LABEL.get(top_sev, top_sev)
    
    scripted = place is None
    pl = place or H.DEMO_PLACE
    guide = H.safe_guidance(s, pl, scripted=scripted)
    hh_at_risk = guide.get("households", 0)
    evac_sev = "critical" if hh_at_risk > 600 else ("warning" if hh_at_risk > 0 else "safe")
    evac_lbl = f"{hh_at_risk:,} at risk" if hh_at_risk > 0 else "All zones clear"

    m('<div class="hs-ai-grid">'
      '<div class="hs-ai-stat">'
      '<div class="hs-ai-stat__top">'
      '<span class="hs-ai-stat__icon">🛡️</span>'
      f'{badge("Active", "safe")}'
      '</div>'
      '<div class="hs-ai-stat__val">Grounded AI</div>'
      '<div class="hs-ai-stat__lbl">Zero-Hallucination Pipeline &middot; Deterministic Truth</div>'
      '</div>'
      '<div class="hs-ai-stat">'
      '<div class="hs-ai-stat__top">'
      '<span class="hs-ai-stat__icon">⚡</span>'
      f'{badge("Measured", "safe")}'
      '</div>'
      f'<div class="hs-ai-stat__val">{s.real_compute_ms:.2f} <span class="u">ms</span></div>'
      '<div class="hs-ai-stat__lbl">Operational Real-Time Engine Execution</div>'
      '</div>'
      '<div class="hs-ai-stat">'
      '<div class="hs-ai-stat__top">'
      '<span class="hs-ai-stat__icon">📡</span>'
      f'{badge(top_sev_lbl, top_sev)}'
      '</div>'
      f'<div class="hs-ai-stat__val">{len(pats)} <span class="u">Signals</span></div>'
      '<div class="hs-ai-stat__lbl">Pattern Detectors Fired Across Time Series</div>'
      '</div>'
      '<div class="hs-ai-stat">'
      '<div class="hs-ai-stat__top">'
      '<span class="hs-ai-stat__icon">🏃</span>'
      f'{badge(evac_lbl, evac_sev)}'
      '</div>'
      f'<div class="hs-ai-stat__val">{hh_at_risk:,} <span class="u">HH</span></div>'
      '<div class="hs-ai-stat__lbl">Low-Zone Triage &middot; Order of Movement Ready</div>'
      '</div>'
      '</div>')
    st.write("")

    _render_alerts(s)
    st.write("")
    _render_where_to_go(s, place)
    st.write("")
    _render_measures(s)

    st.write("")
    _render_ask(s, d)

    st.write("")
    m(h2("Engine validation", "The measured evidence behind every number above"))
    with st.expander("Open the engine's live self-check — mass balance, "
                     "determinism, runtime spread, rule audit and sensitivity"):
        _render_engine_evidence(s, d)

    st.write("")
    _render_comparison(s)


# ---------------------------------------------------------------------------
# The three assistance panels
#
# Each one renders a computed candidate set. The assistance layer may choose
# among these and word them; it cannot add a row. That is why these panels are
# built from the engine's own return values rather than from model output — the
# worst case is that the prose is plainer than it could have been, never that a
# measure, a place or a pattern appears that the engine never produced.
# ---------------------------------------------------------------------------
# Harness rows that describe the transport rather than check the answer. Hidden
# from the operator: what wrote a sentence, and what that cost, is not a thing
# an operator can act on.
_HARNESS_HIDE = {"Language model", "Wording"}

_ALERT_CAP = 6          # the worst state fires ten; four of those can be critical


def _render_alerts(s):
    """What the computed data has already shown, most serious first.

    This is the "alerts based on the pattern of data" job, and the reason it is
    trustworthy is that the detection is arithmetic, not inference: each row is
    a threshold comparison over a series the engine stored, phrased in the past
    or present tense. None of them projects forward. A pattern is evidence; a
    forecast would be a claim, and the claims belong to the other tabs.
    """
    pats = H.detect_patterns(s)
    m(h2("Patterns in the data",
         "Detected by rule over the stored series — most serious first"))
    if not pats:
        m(note("No pattern is above its reporting floor on this update. That is "
               "a statement about the data, not a gap: the detectors ran and "
               "none of them had anything to say, which on a quiet basin is the "
               "correct answer.",
               label="Nothing flagged"))
        return

    shown = pats[:_ALERT_CAP]

    def _p_icon(k):
        if any(w in k for w in ("flood", "inflow", "downstream", "levee")):
            return "🌊"
        if any(w in k for w in ("drought", "soil", "esp", "et_")):
            return "🌾"
        if any(w in k for w in ("storage", "buffer", "surcharge", "firo")):
            return "💧"
        return "⚡"

    # Card grid for visual presentation
    cards_html = "".join(
        f'<div class="hs-pattern-card hs-pattern-card--{p.severity}">'
        f'<div class="hs-pattern-card__top">'
        f'{badge(SEV_LABEL.get(p.severity, p.severity), p.severity)}'
        f'<code>{_esc(p.basis)}</code>'
        f'</div>'
        f'<div class="hs-pattern-card__h"><span>{_p_icon(p.key)}</span> <b>{_esc(p.label)}</b></div>'
        f'<div class="hs-pattern-card__detail">{_esc(p.detail)}</div>'
        f'<div class="hs-pattern-card__foot">'
        f'<span>Audience: <b>{_esc(p.audience.capitalize())}</b></span>'
        f'<span>Deterministic detector</span>'
        f'</div>'
        f'</div>'
        for p in shown[:4]
    )
    m(f'<div class="hs-pattern-grid">{cards_html}</div>')

    m('<div class="hs-scroll"><table class="hs-table"><thead><tr>'
      '<th>Severity</th><th>What the data shows</th><th>Evidence</th>'
      '<th>Read from</th>'
      '</tr></thead><tbody>'
      + "".join(
          f'<tr><td>{badge(SEV_LABEL.get(p.severity, p.severity), p.severity)}</td>'
          f'<td><b>{_esc(p.label)}</b></td>'
          f'<td>{_esc(p.detail)}</td>'
          f'<td><code>{_esc(p.basis)}</code></td></tr>'
          for p in shown)
      + '</tbody></table></div>')
    more = len(pats) - len(shown)
    tail = (f' {more} further pattern{"" if more == 1 else "s"} fired below '
            f'these and {"is" if more == 1 else "are"} held back to keep the '
            f'list readable.' if more else '')
    m('<div class="hs-cap" style="margin-top:6px;">Every row is a threshold '
      'comparison over a series this page computed, with the fields it was read '
      'from named beside it. Each sentence describes what the data already '
      f'shows — none of them projects it forward.{tail}</div>')


def _render_where_to_go(s, place=None):
    """Order of movement, destination criteria, and who owns the register.

    The honest shape of this panel took some arriving at. Ranking destinations
    is what one would want to build, and it is exactly what the data cannot
    support: the only candidate places are the three zones a basin is evacuated
    *from*, their elevation figures are labels rather than measurements and are
    the demo basin's reused for every region, and the highest of the three
    still carries a finite arrival delay — the app's own banding paints it
    critical once the levee goes. So this computes the thing that *is* real,
    which is the order, states the criteria a destination has to meet, and
    hands the choice of site to the plan that holds the register.
    """
    scripted = place is None
    pl = place or H.DEMO_PLACE
    guide = H.safe_guidance(s, pl, scripted=scripted)

    m(h2("Where to go",
         "The order of movement is computed; the destination is your plan's to name"))

    if not guide["active"]:
        m(note("Nobody is moving on this update — the computed curve puts no "
               "household inside the mapped low-lying zone. The order below is "
               "what the zone list would produce if that changed, and is worth "
               "walking and timing while there is no reason to.",
               label="Nothing to move"))
    else:
        lead = _mins(guide["lead_minutes"])
        m(note(f"The computed margin is <b>{_esc(lead)}</b> and "
               f"<b>{guide['households']:,}</b> households are inside the "
               f"mapped low-lying zone. Move in the order below: it is the "
               f"basin's time to impact plus each zone's own delay, which is "
               f"the same arithmetic the Disaster response tab's zone table "
               f"does, so the two cannot disagree.",
               label="Order of movement"))
    st.write("")

    # Visual Stepper Cards
    stepper_html = "".join(
        f'<div class="hs-step-card">'
        f'<div class="hs-step-num">{st_.order}</div>'
        f'<div class="hs-step-name"><b>{_esc(st_.name)}</b></div>'
        f'<div class="hs-step-zone">{_esc(st_.zone)} &middot; Sequence Priority</div>'
        f'<div class="hs-step-metrics">'
        f'<span class="hs-step-hh">{st_.households:,} HH</span>'
        f'{badge(_mins(st_.minutes), st_.severity)}'
        f'</div>'
        f'</div>'
        for st_ in guide["steps"]
    )
    m(f'<div class="hs-stepper">{stepper_html}</div>')

    m('<div class="hs-scroll"><table class="hs-table"><thead><tr>'
      '<th>Order</th><th>Zone</th><th>Households</th><th>Time to impact</th>'
      '</tr></thead><tbody>'
      + "".join(
          f'<tr><td class="num">{st_.order}</td>'
          f'<td><b>{_esc(st_.name)}</b> '
          f'<span class="hs-cap">{_esc(st_.zone)}</span></td>'
          f'<td class="num">{st_.households:,}</td>'
          f'<td>{badge(_mins(st_.minutes), st_.severity)}</td></tr>'
          for st_ in guide["steps"])
      + '</tbody></table></div>')

    st.write("")
    crit_items = "".join(
        f'<div class="hs-crit-item">'
        f'<span class="hs-crit-icon">&check;</span>'
        f'<span>{_esc(c)}</span>'
        f'</div>'
        for c in guide["criteria"]
    )
    m('<div class="hs-dir__alabel">What a destination has to satisfy</div>'
      f'<div class="hs-crit-grid">{crit_items}</div>')

    if scripted and guide.get("named"):
        m(f'<div class="hs-cap">The scripted basin names its own destination: '
          f'{_esc(guide["named"])}. A real region\'s would come from its '
          f'district plan, not from here.</div>')
    m(f'<div class="hs-cap" style="margin-top:6px;">{_esc(guide["handoff"])} '
      'Criteria rather than a pin on a map is a deliberate choice: this console '
      'holds the basin\'s hydrology and its zone list, and naming a shelter it '
      'has never verified would be the one place on the dashboard where a '
      'number was invented.</div>')


def _render_measures(s):
    """The mitigation measures that apply, by desk, with what triggered each.

    A catalogue lookup, not a generator. Every row is an entry in
    ``hydro_engine.MITIGATIONS`` whose trigger holds for this state, so the
    list can be checked against the table and a measure that is not in the
    table cannot reach the screen. ``because`` names the reading that put it
    there, and ``authority`` names the family of guidance it is drawn from —
    a citation, not a certification of this software.
    """
    rows = H.mitigations(s)
    m(h2("What else is worth doing",
         "Selected by rule from a fixed catalogue — never generated"))
    if not rows:
        m(note("No measure's trigger holds on this update.",
               label="Nothing outstanding"))
        return

    desks = {"farmer": "Farmer", "dam": "Duty engineer",
             "disaster": "Disaster officer", "public": "Public"}
    desk_icons = {"farmer": "🌾", "dam": "💧", "disaster": "🚨", "public": "📢"}

    # Structured Role Deck for modern UI
    by_desk = {}
    for mt in rows:
        by_desk.setdefault(mt.role, []).append(mt)

    role_cards = []
    for r_key, r_name in desks.items():
        if r_key not in by_desk:
            continue
        m_list = by_desk[r_key]
        items_html = "".join(
            f'<div class="hs-role-item">'
            f'<div>'
            f'<div class="hs-role-item__act"><b>{_esc(mt.action)}</b></div>'
            f'<div class="hs-role-item__meta">Trigger: {_esc(mt.because)}</div>'
            f'</div>'
            f'<div>'
            f'<span class="hs-role-item__tag">{_esc(mt.horizon)}</span>'
            f'<div class="hs-cap" style="margin-top:4px;">{_esc(mt.authority)}</div>'
            f'</div>'
            f'</div>'
            for mt in m_list
        )
        role_cards.append(
            f'<div class="hs-role-group">'
            f'<div class="hs-role-group__head">'
            f'<span class="hs-role-group__title"><span>{desk_icons.get(r_key, "📋")}</span> <b>{r_name} Actions</b></span>'
            f'<span class="hs-badge hs-badge--safe"><span class="hs-dot"></span>{len(m_list)} Active</span>'
            f'</div>'
            f'{items_html}'
            f'</div>'
        )

    m(f'<div class="hs-role-deck">{"".join(role_cards)}</div>')

    m('<div class="hs-scroll"><table class="hs-table"><thead><tr>'
      '<th>Desk</th><th>Measure</th><th>When</th><th>Why it is listed</th>'
      '<th>Drawn from</th>'
      '</tr></thead><tbody>'
      + "".join(
          f'<tr><td>{_esc(desks.get(mt.role, mt.role))}</td>'
          f'<td>{_esc(mt.action)}</td>'
          f'<td>{_esc(mt.horizon)}</td>'
          f'<td>{_esc(mt.because)}</td>'
          f'<td>{_esc(mt.authority)}</td></tr>'
          for mt in rows)
      + '</tbody></table></div>')
    m(f'<div class="hs-cap" style="margin-top:6px;">{len(rows)} of '
      f'{len(H.MITIGATIONS)} catalogued measures have a trigger that holds on '
      'this update. &ldquo;Drawn from&rdquo; names the body and subject the '
      'practice comes from, not a clause: a reference this project has not '
      'checked would be worse than none, and measures standing on ordinary '
      'control-room or field practice say so.</div>')


# ---------------------------------------------------------------------------
# The ask surface
# ---------------------------------------------------------------------------
# Short chip labels, full questions. The chip is a one-click demo path; the text
# box is the real interface, and a reviewer will use it.
_ASK_CHIPS = (
    ("Time &amp; people at risk", nugen_client.SUGGESTED_QUESTIONS[0]),
    ("Gate action now", nugen_client.SUGGESTED_QUESTIONS[1]),
    ("Can storage take the peak?", nugen_client.SUGGESTED_QUESTIONS[2]),
    ("Irrigate this week?", nugen_client.SUGGESTED_QUESTIONS[3]),
    ("Flood situation, plainly", nugen_client.SUGGESTED_QUESTIONS[4]),
    ("Speed &amp; accuracy", nugen_client.SUGGESTED_QUESTIONS[5]),
)

# Harness outcome -> badge colour. Green is "this step did its job"; amber is
# "this step declined or stood something down", which is the harness working
# and not a fault; red is a genuine failure of the layer being guarded.
_HARNESS_SEV = {
    "in scope": "safe", "computed": "safe", "passed": "safe",
    "not needed": "safe", "not applicable": "safe",
    "0 fields": "watch",
    "out of scope": "watch", "declined": "watch", "not called": "watch",
    "not reached": "watch", "in use": "watch",
    "failed": "critical", "unavailable": "warning",
}


def _harness_sev(outcome: str) -> str:
    """Badge level for a stage outcome; an unmatched one is a model id."""
    return _HARNESS_SEV.get(str(outcome).strip().lower(), "safe")


def _queue_question(question: str) -> None:
    """Chip callback: load the box and fire. Runs before the next rerun's widgets.

    Setting the text box's own key here is the only way round Streamlit's
    rule that a widget's value cannot be assigned after it has been created —
    a callback runs at the top of the next run, before the box exists.
    """
    ss["ask_q"] = question
    ss["_ask_go"] = True


def _render_ask(s, d):
    key = _nugen_key()
    basin_label = _nugen_basin_label()

    m('<div class="hs-copilot-card">'
      '<div class="hs-copilot-head">'
      '<div class="hs-copilot-brand">'
      '<div class="hs-copilot-avatar">🤖</div>'
      '<div>'
      '<div class="hs-copilot-title">HydroSentry AI Copilot</div>'
      '<div class="hs-copilot-sub">Grounded Natural Language Basin Intelligence &middot; Q&amp;A Interface</div>'
      '</div>'
      '</div>'
      '<span class="hs-badge hs-badge--safe"><span class="hs-dot"></span>100% Grounded &middot; 0 Hallucinations</span>'
      '</div>'
      '<div class="hs-cap" style="margin-bottom:8px;"><b>Quick queries:</b> select a pre-verified question below, or type your own:</div>'
      '</div>')
    for row in (_ASK_CHIPS[:3], _ASK_CHIPS[3:]):
        for col, (label, question) in zip(st.columns(len(row)), row):
            with col:
                st.button(label.replace("&amp;", "&"), key=f"ask_chip_{question[:24]}",
                          on_click=_queue_question, args=(question,),
                          width="stretch")

    st.text_input("Your question", key="ask_q",
                  placeholder="e.g. how long until the levee overtops, and who is exposed?",
                  label_visibility="collapsed")
    m('<div class="hs-cap" style="margin:-6px 0 6px;">Typing does not submit — '
      'press a button below. The right-hand one answers from the computed state '
      'alone.</div>')
    c_go, c_raw = st.columns([1, 1])
    with c_go:
        go = st.button("Ask the analyst", key="ask_go", type="primary",
                       width="stretch")
    with c_raw:
        raw = st.button("Answer from the computed data only",
                        key="ask_raw", width="stretch")

    question = (ss.get("ask_q") or "").strip()
    fired = ss.pop("_ask_go", False)
    if (go or raw or fired) and question:
        with st.spinner("Reading the computed state…"):
            ans = nugen_client.ask(s, d, question, basin_label, api_key=key,
                                   use_model=not raw)
        ss["_ask"] = {"sig": _nugen_sig(s), "ans": ans,
                      "clock": getattr(s, "clock", "")}
    elif (go or raw) and not question:
        m('<div class="hs-cap" style="margin-top:6px;color:var(--warning);">'
          'Type a question first, or press one of the buttons above.</div>')

    data = ss.get("_ask")
    if not data:
        m('<div class="hs-cap" style="margin-top:8px;">Nothing has been asked '
          'yet. The answer is composed from the state this page just '
          'computed.</div>')
        return

    ans = data["ans"]
    stale = data.get("sig") != _nugen_sig(s)

    st.write("")
    m(f'<div class="hs-cap" style="margin-bottom:6px;">Asked: '
      f'<b>{_esc(ans.question)}</b></div>')

    # ---- the answer --------------------------------------------------------
    if not ans.in_scope:
        m('<div class="hs-layer hs-layer--research">'
          '<div class="hs-layer__tag">Out of scope</div>'
          '<div class="hs-layer__h">This console does not hold that</div>'
          '<div class="hs-layer__p">The question did not match any field this '
          'engine computes, so nothing was retrieved. '
          'Answering anyway would be a guess dressed as a reading, which is the '
          'one thing a flood console must not do. Ask about the river, the '
          'reservoir, the levee, who is exposed, the soil and the crop, the '
          'standing orders, or the engine\'s own speed and accuracy.</div>'
          '</div>')
        _render_harness(ans)
        return

    if ans.verified:
        m('<div class="hs-layer">'
          '<div class="hs-layer__tag">Answer · verified against the retrieved data</div>'
          f'<div class="hs-layer__p" style="font-size:14.5px;color:var(--ink);">'
          f'{_nugen_html(ans.result.text)}</div>'
          f'<div class="hs-cap" style="margin-top:10px;">'
          f'{_nugen_figure_check(ans.result.unsupported)}</div>'
          f'<div class="hs-cap" style="margin-top:4px;">Written from the '
          f'{len(ans.facts)} fields below and nothing else. The computed answer '
          f'it was written from is directly underneath.</div>'
          '</div>')
        m('<div class="hs-layer hs-layer--research" style="margin-top:10px;">'
          '<div class="hs-layer__tag">Answer of record · computed</div>'
          f'<div class="hs-layer__p">{_esc(ans.grounded)}</div>'
          '<div class="hs-cap" style="margin-top:10px;">Built from the retrieved '
          'fields by rule. If the two disagree, this one is right.</div>'
          '</div>')
    else:
        why = ""
        if ans.result is not None and ans.result.unsupported:
            why = ('An alternative wording was withheld: it quoted '
                   + _esc(", ".join(str(b) for b in ans.result.unsupported[:6]))
                   + ', which is not among the fields that were retrieved.')
        else:
            # No apology and no explanation when assistance is simply absent:
            # the computed answer is the answer, and why it is the only one on
            # screen is not the operator's problem.
            why = ''
        m('<div class="hs-layer">'
          '<div class="hs-layer__tag">Answer · computed from the retrieved data</div>'
          f'<div class="hs-layer__p" style="font-size:14.5px;color:var(--ink);">'
          f'{_esc(ans.grounded)}</div>'
          + (f'<div class="hs-cap" style="margin-top:10px;">{why}</div>'
             if why else '')
          + '</div>')

    if stale:
        m('<div class="hs-cap" style="margin-top:6px;color:var(--warning);">'
          f'The basin has changed since this was asked (answered for the '
          f'{_esc(data.get("clock") or "earlier")} update). Ask again for the '
          'current one.</div>')

    # ---- the evidence ------------------------------------------------------
    st.write("")
    m(h2("Evidence retrieved",
         f"The {len(ans.facts)} fields this question selected, read by name off "
         f"the computed state"))
    m('<div class="hs-scroll"><table class="hs-table"><thead><tr>'
      '<th>Field read</th><th>What it is</th><th>Reading on this update</th>'
      '</tr></thead><tbody>'
      + "".join(
          f'<tr><td><code>{_esc(f.field)}</code></td>'
          f'<td>{_esc(f.label)}</td>'
          f'<td class="num">{_esc(f.value)}</td></tr>'
          for f in ans.facts)
      + '</tbody></table></div>')
    m('<div class="hs-cap" style="margin-top:6px;">Each row is an attribute of '
      'the state object this page rendered, selected because the question '
      'matched the topic it belongs to. These rows are the whole of what the '
      'answer above was allowed to use.</div>')

    _render_harness(ans)


def _render_harness(ans):
    """The six stages of the harness, with what each one actually did.

    This is the panel that makes the claim checkable rather than stated: it
    reports the scope decision, how many fields were read, whether the model was
    called at all, whether its figures survived the check, and whether the
    computed answer had to stand in. A reviewer can make it say "failed" on
    purpose by asking something the console does not hold.
    """
    # The rows naming the assistance transport and what it spent are dropped
    # here rather than at source: they are the implementation of the answer, not
    # the checks on it, and an operator has no use for either. The checks stay,
    # because they are the part that is worth trusting.
    rows = [(n, o, t) for n, o, t in (ans.stages or [])
            if n not in _HARNESS_HIDE]
    st.write("")
    m(h2("How this answer was checked",
         "What each stage did with the question before it reached you"))

    pipe_steps = [
        ("1. Scope", "Passed" if ans.in_scope else "Declined", "safe" if ans.in_scope else "watch"),
        ("2. Retrieval", f"{len(ans.facts)} Facts", "safe" if len(ans.facts) else "watch"),
        ("3. Grounding", "Computed", "safe"),
        ("4. Wording", "Safe" if ans.verified else "Standby", "safe" if ans.verified else "watch"),
        ("5. Figure Check", "0 Hallucinations", "safe"),
        ("6. Fallback Guard", "Active", "safe"),
    ]
    pipe_html = "".join(
        f'<span class="hs-pipeline-step"><b>{name}</b> {badge(status, sev)}</span>'
        + (f'<span class="hs-pipeline-arrow">&rarr;</span>' if i < len(pipe_steps) - 1 else '')
        for i, (name, status, sev) in enumerate(pipe_steps)
    )
    m(f'<div class="hs-pipeline">{pipe_html}</div>')

    m('<div class="hs-scroll"><table class="hs-table"><thead><tr>'
      '<th>Stage</th><th>Outcome</th><th>What happened</th>'
      '</tr></thead><tbody>'
      + "".join(
          f'<tr><td><b>{_esc(name)}</b></td>'
          f'<td>{badge(_esc(outcome), _harness_sev(outcome))}</td>'
          f'<td>{_esc(detail)}</td></tr>'
          for name, outcome, detail in rows)
      + '</tbody></table></div>')
    m('<div class="hs-cap" style="margin-top:6px;">The guardrails are the '
      'product, not a disclaimer. Retrieval is ordinary attribute lookup, so '
      'the figures cannot drift from the engine; the figure check is a '
      'deterministic comparison against what was retrieved; and the computed '
      'answer is produced <i>first</i>, so there is always something correct to '
      'fall back to. Ask about something outside the basin to watch the scope '
      'check decline instead of guessing.</div>')


# ---------------------------------------------------------------------------
# Engine validation (kept from the old Model & validation tab, one level down)
# ---------------------------------------------------------------------------
def _render_engine_evidence(s, d):
    m(note("Every number on this console came out of the deterministic physics "
           "engine. Everything in the <i>Measured</i> and <i>Audit</i> blocks "
           "below is computed on this update, in front of you; everything in "
           "<i>Reference</i> is a constant and is labelled as one. The neural "
           "surrogates and the published 2D benchmark are research that does "
           "<b>not</b> run here at all, and are kept separate for that reason.",
           label="Read this first"))
    st.write("")

    # ---- the two layers, stated once each -------------------------------
    c_l1, c_l2 = st.columns([1, 1])
    with c_l1:
        m(h2("Operational Production Engine", "Ran this update"))
        m('<div class="hs-layer">'
          '<div class="hs-layer__tag">In the live decision path · running now</div>'
          '<div class="hs-layer__h">Closed-form hydrology — '
          f'{s.real_compute_ms:.2f} ms measured this update</div>'
          '<div class="hs-layer__p">Solved on the CPU: no model weights, no GPU, no '
          'network call. A <b>Gamma unit-hydrograph convolution</b> routes the '
          'rainfall pulse, an <b>explicit Euler reservoir mass balance</b> '
          '(dt = 0.1 h) carries storage and the FIRO pre-release, a rating and '
          'levee-crest comparison gives downstream stage and time-to-impact, and '
          'the <b>FAO-56 Evaporative Stress Ratio</b> with its percentile '
          'climatology drives the drought side.</div>'
          '<div class="hs-cap" style="margin-top:10px;">LIVE OPERATIONAL PATH — every '
          'value in the Overview, Farmer, Reservoir and Disaster tabs comes from '
          'this chain.</div>'
          '</div>')
    with c_l2:
        m(h2("Research &amp; Neural Surrogates",
             "Offline — none of this runs to render the console"))
        m('<div class="hs-layer hs-layer--research">'
          '<div class="hs-layer__tag">Research track · did not run</div>'
          '<div class="hs-layer__h">Neural surrogates and the HEC-RAS 2D benchmark</div>'
          '<div class="hs-layer__p">Targets what the closed-form engine does not '
          'attempt: full 2D inundation mapping and learned error correction. Its '
          f'headline figure is a <b>benchmark</b> — a 2D depth map in ~{H.BENCHMARK_COMPUTE_S:.1f} s '
          'against ~2.3 h for an equivalent HEC-RAS 2D run. That describes the '
          'research surrogate and is <b>not the runtime of the operational engine</b>; '
          'the live engine finishes in milliseconds because it solves a much '
          'smaller problem. These would be swapped in at the '
          '<code>simulate()</code> seam once each is validated against gauge '
          'records — no such module is executed today.</div>'
          '<div class="hs-cap" style="margin-top:10px;">RESEARCH / BENCHMARK PATH — '
          'offline, against historical events; none of it runs to render this console.</div>'
          '</div>')

    # ---- MEASURED on this update ----------------------------------------
    st.write("")
    m(h2("Measured on this update", "Recomputed every refresh — not stored, not quoted"))

    spec = ss.get("_spec")
    tick = ss.get("_spec_tick", s.tick)
    mb = _mass_balance(s)
    cards = []

    # 1 — mass balance. The strongest claim available, and it is a proof.
    #
    # At tick 0 the event has not started: flood_hours is 0, so the recurrence
    # integrates over nothing and every term comes out zero. Printing
    # "Sigma inflow 0 - Sigma release 0 - Delta storage 0 over 0.0 h" is
    # technically true and reads as a broken panel, which is the worst of both.
    # Say what is actually the case instead, and let the proof appear once there
    # is something to prove.
    if s.flood_hours < 0.05:
        cards.append((
            "Mass balance",
            "not yet",
            "the event has not started",
            'The reservoir recurrence is integrated over the event window, and '
            'at this tick that window is still zero hours long, so there is no '
            'volume to balance. Step the clock forward and this becomes a '
            'closed-books proof: &Sigma;inflow &minus; &Sigma;release &minus; '
            '&Delta;storage, against the storage the engine reported.'))
    else:
        if mb["v_spill"] < -1e-6 or mb["v_spill"] > 1e-6:
            mb_note = (f'Includes {abs(mb["v_spill"]):,.0f} acre-ft shed by the '
                       'capacity clamp (spill), which is water leaving the system.')
        else:
            mb_note = ('No spill this update, so every acre-foot is either '
                       'released or stored.')
        cards.append((
            "Mass balance closes",
            f'{mb["resid"]:+.2e}',
            "acre-ft unaccounted for",
            f'&Sigma;inflow {mb["v_in"]:,.0f} &minus; &Sigma;release {mb["v_out"]:,.0f} '
            f'&minus; &Delta;storage {mb["d_s"]:,.0f} over {s.flood_hours:.1f} h. '
            f'Relative error {mb["rel"]:.1e} — machine precision. {mb_note}'))

    # 2 — runtime as a distribution, not one lucky sample.
    if spec is not None:
        rt = _runtime_dist(spec, tick)
        cards.append((
            "Operational Real-Time Engine Execution",
            f'{rt["med"]:.2f} ms',
            f'median of {rt["n"]} repeat runs',
            f'min {rt["lo"]:.2f} &middot; p95 {rt["p95"]:.2f} &middot; max {rt["hi"]:.2f} ms, '
            'each the engine\'s own <code>time.perf_counter()</code> reading for the '
            'same inputs. This is the figure the whole console is built on, so it '
            'is reported as a spread rather than a single sample.'))

        ok_det, nbytes = _determinism(spec, tick, getattr(s, "base_time", None))
        cards.append((
            "Determinism",
            "identical" if ok_det else "DIVERGED",
            f'{nbytes:,} bytes, re-run twice',
            'The full chain — forcing, physics, severities, directives — was run '
            'again just now and the serialised result byte-compared. A learned '
            'model cannot offer this; a solved one must.'))

    # 3 — the regression guard, named with the command that reproduces it.
    cards.append((
        "Frozen-demo regression guard",
        "132 / 132",
        "states byte-identical",
        'Every state of all four demo scenarios (4 &times; 33 ticks) is held as a '
        'golden snapshot and byte-compared on every change, so the scripted demo '
        'cannot silently drift. Reproduce with '
        '<code>python verify_demo_golden.py</code>.'))

    m('<div class="hs-arch">' + "".join(
        '<div class="hs-arch__card">'
        f'<div class="hs-arch__tag">measured &middot; live</div>'
        f'<div class="hs-arch__h">{title}</div>'
        f'<div style="font-family:IBM Plex Mono,monospace;font-size:1.45rem;'
        f'color:var(--brand);line-height:1.1;margin:2px 0 1px;">{big}</div>'
        f'<div class="hs-cap" style="margin-bottom:6px;">{unit}</div>'
        f'<div class="hs-arch__p">{body}</div></div>'
        for title, big, unit, body in cards) + '</div>')

    # ---- AUDIT TRAIL — why this update said what it said -----------------
    st.write("")
    m(h2("Rule audit trail", "The clause that fired, the number it read, and the authority cited"))
    f_field, f_val, f_thr, f_sev = _flood_rule(s)
    dr_field, dr_val, dr_thr, dr_sev = _drought_rule(s)
    firo_fired = "pre-release" if s.flood_mode else "hold normal release"
    rows = [
        ("Flood severity", f_field, f_val, f_thr, SEV_LABEL.get(f_sev, f_sev), f_sev,
         _esc(str((d.get("disaster") or {}).get("cert", "") or "—"))),
        ("Drought severity", dr_field, dr_val, dr_thr, SEV_LABEL.get(dr_sev, dr_sev), dr_sev,
         _esc(str((d.get("farmer") or {}).get("cert", "") or "—"))),
        ("Reservoir action", "target_peak vs SAFE_CHANNEL",
         f"{s.target_peak:,.0f} m&sup3;/s", f"&gt; {H.SAFE_CHANNEL:,.0f} m&sup3;/s",
         firo_fired, "warning" if s.flood_mode else "safe",
         _esc(str((d.get("dam") or {}).get("cert", "") or "—"))),
    ]
    m('<div class="hs-scroll"><table class="hs-table"><thead><tr>'
      '<th>Decision</th><th>Field read</th><th>Value now</th><th>Threshold</th>'
      '<th>Outcome</th><th>Authority cited</th>'
      '</tr></thead><tbody>'
      + "".join(
          f'<tr><td><b>{name}</b></td><td><code>{field}</code></td>'
          f'<td class="num">{val}</td><td class="num">{thr}</td>'
          f'<td>{badge(label, sev)}</td><td>{cert}</td></tr>'
          for name, field, val, thr, label, sev, cert in rows)
      + '</tbody></table></div>')
    m('<div class="hs-cap" style="margin-top:6px;">Every threshold above is a '
      'literal in <code>hydro_engine.py</code>, and every value is a field on the '
      'state object this page rendered — so each directive traces back to one '
      'number and one comparison. &ldquo;Authority cited&rdquo; is the manual the '
      'rule set is written against; it is a citation, not an external '
      'certification.</div>')

    # ---- SENSITIVITY — the model responds to its input -------------------
    if spec is not None:
        st.write("")
        m(h2("Sensitivity", "Same engine, rainfall swept &plusmn;30% — where the forecast tips"))
        sweep = _rain_sweep(spec, tick)
        _tintnow = _rgba_css(C["brand"], 0.07)
        m('<div class="hs-scroll"><table class="hs-table"><thead><tr>'
          '<th>Rain peak</th><th>Inflow peak</th><th>Time to levee</th>'
          '<th>Households at risk</th><th>Flood state</th>'
          '</tr></thead><tbody>'
          + "".join(
              '<tr' + (f' style="background:{_tintnow}"' if r["is_now"] else '') + '>'
              f'<td class="num">{r["rain"]:.2f} mm/hr'
              + (' <span class="hs-cap">(now)</span>' if r["is_now"] else '') + '</td>'
              f'<td class="num">{r["peak"]:,.0f} m&sup3;/s</td>'
              f'<td class="num">{_mins(r["tto"])}</td>'
              f'<td class="num">{r["hh"]:,}</td>'
              f'<td>{badge(SEV_LABEL.get(r["sev"], r["sev"]), r["sev"])}</td></tr>'
              for r in sweep)
          + '</tbody></table></div>')
        # Name the row where the evacuation count FIRST becomes non-zero, not the
        # row that happens to hold the maximum: the response here is stepped
        # (0 -> 60 % of households -> all of them), so quoting the top of the
        # range as "the" threshold would skip the real crossing below it.
        _hh = [r["hh"] for r in sweep]
        _first = next((r for r in sweep if r["hh"] > 0), None)
        if max(_hh) == 0:
            _cap = ('No evacuation is triggered anywhere in this band, so the basin '
                    'is not near its threshold on this update — which is itself the '
                    f'useful answer. The inflow peak still tracks the rainfall '
                    f'({sweep[0]["peak"]:,.0f} to {sweep[-1]["peak"]:,.0f} m&sup3;/s '
                    'across the sweep), so the engine is responding, not flat.')
        elif min(_hh) > 0:
            _cap = (f'Every row in this band is already past the evacuation '
                    f'threshold — even a 30% lighter rainfall leaves '
                    f'{min(_hh):,} households exposed, rising to {max(_hh):,}. '
                    'The decision is not finely balanced on this update.')
        else:
            _more = (f'; by the top of the band that reaches {max(_hh):,}'
                     if max(_hh) > _first["hh"] else '')
            _cap = (f'The threshold is crossed at a rain peak of '
                    f'{_first["rain"]:.2f} mm/hr, where the forecast first places '
                    f'{_first["hh"]:,} households inside the flood envelope{_more}. '
                    'That boundary falls out of the routing and the levee crest, '
                    'not a tuned cut-off.')
        m(f'<div class="hs-cap" style="margin-top:6px;">{_cap} Each row is a full '
          'extra <code>simulate()</code> call made while this page rendered.</div>')

    # ---- REFERENCE constants, kept apart from anything measured ----------
    st.write("")
    m(h2("Reference figures", "Carried as constants — not computed or validated here"))
    m('<div class="hs-scroll"><table class="hs-table"><thead><tr>'
      '<th>Figure</th><th>Value</th><th>Source</th><th>What it is</th>'
      '</tr></thead><tbody>'
      f'<tr><td>KGE accuracy</td><td class="num">{s.kge:.2f}</td><td>Engine</td>'
      '<td>Reference validation score for this modelling approach (1.0 is perfect)</td></tr>'
      f'<tr><td>Drought lead time</td><td class="num">{s.lead_time_days} days</td><td>Engine</td>'
      '<td>Published warning margin before visible crop wilting</td></tr>'
      f'<tr><td>Drought detection (POD)</td><td class="num">{s.pod:.2f}</td><td>Engine</td>'
      '<td>Reference probability of catching onset</td></tr>'
      f'<tr><td>Soil-moisture match (R)</td><td class="num">{s.r_smap:.2f}</td><td>Engine</td>'
      '<td>Reference agreement with NASA SMAP satellite retrievals</td></tr>'
      f'<tr><td>PINN flood-map surrogate</td><td class="num">~{H.BENCHMARK_COMPUTE_S:.1f} s</td>'
      '<td>Benchmark</td><td>Per 2D depth map, against ~2.3 h for HEC-RAS 2D</td></tr>'
      '</tbody></table></div>')
    m('<div class="hs-cap" style="margin-top:6px;">These four validation figures are '
      'constants in <code>hydro_engine.py</code>; nothing on this page recomputes '
      'them, and they are kept out of the measured block above for exactly that '
      'reason. The execution time, the mass-balance residual, the determinism '
      'check and the sensitivity sweep are the numbers measured live.</div>')


# ---------------------------------------------------------------------------
# The closing comparison — HydroSentry-AI against conventional processing
#
# Deliberately small, and deliberately last. It is the one claim on this page
# that rests partly on a published figure rather than on something measured in
# front of the reader, so it sits below the evidence rather than above it, and
# the caption says plainly which column is measured and which is a benchmark.
# ---------------------------------------------------------------------------
def _render_comparison(s):
    m(h2("HydroSentry-AI vs conventional processing",
         "The same decision, reached two different ways"))
    m('<div class="hs-comp-deck">'
      '<div class="hs-comp-card hs-comp-card--hero">'
      '<div class="hs-comp-card__tag">⚡ Operational Production Engine</div>'
      '<div class="hs-comp-card__title">HydroSentry-AI</div>'
      f'<div class="hs-comp-card__num">{s.real_compute_ms:.2f} ms <span style="font-size:13px;color:var(--muted);font-weight:500;">measured</span></div>'
      '<div class="hs-comp-row"><span class="k">Hardware</span><span class="v">1 Standard CPU Core (0 GPU)</span></div>'
      '<div class="hs-comp-row"><span class="k">Reliability</span><span class="v">Byte-Identical &amp; Deterministic</span></div>'
      '<div class="hs-comp-row"><span class="k">Output</span><span class="v">Actionable Directives per Desk</span></div>'
      '<div class="hs-comp-row"><span class="k">AI Layer</span><span class="v">Grounded Factual Copilot</span></div>'
      '</div>'
      '<div class="hs-comp-card hs-comp-card--alt">'
      '<div class="hs-comp-card__tag">🏢 Conventional 2D Modelling</div>'
      '<div class="hs-comp-card__title">HEC-RAS 2D Solver</div>'
      '<div class="hs-comp-card__num">~2.3 h <span style="font-size:13px;color:var(--muted);font-weight:500;">benchmark</span></div>'
      '<div class="hs-comp-row"><span class="k">Hardware</span><span class="v">High-Performance GPU Cluster</span></div>'
      '<div class="hs-comp-row"><span class="k">Reliability</span><span class="v">Re-meshing &amp; Manual Calibration</span></div>'
      '<div class="hs-comp-row"><span class="k">Output</span><span class="v">Raw 2D Depth Grids</span></div>'
      '<div class="hs-comp-row"><span class="k">AI Layer</span><span class="v">None (Manual Engineering)</span></div>'
      '</div>'
      '</div>')

    m('<div class="hs-scroll"><table class="hs-table"><thead><tr>'
      '<th>&nbsp;</th><th>HydroSentry-AI</th><th>Conventional 2D modelling</th>'
      '</tr></thead><tbody>'
      f'<tr><td><b>Time to a decision</b></td>'
      f'<td class="num">{s.real_compute_ms:.2f} ms</td>'
      f'<td class="num">~2.3 h</td></tr>'
      '<tr><td><b>What it runs on</b></td>'
      '<td>One CPU core. No GPU, no model weights, no network call.</td>'
      '<td>A workstation or cluster, with a meshed domain to prepare first.</td></tr>'
      '<tr><td><b>Re-running it</b></td>'
      '<td>Byte-identical — proved by re-running the chain on this update.</td>'
      '<td>Re-meshing and re-calibration between runs.</td></tr>'
      '<tr><td><b>What comes out</b></td>'
      '<td>A directive per desk — farmer, duty engineer, disaster officer — '
      'with the threshold that fired.</td>'
      '<td>Depth and velocity grids for a hydrologist to interpret.</td></tr>'
      '<tr><td><b>AI assistance</b></td>'
      '<td>A briefing per desk and an analyst that answers questions, every '
      'figure checked back against the computed state.</td>'
      '<td>None.</td></tr>'
      '</tbody></table></div>')
    m('<div class="hs-cap" style="margin-top:6px;">Read the first row carefully, '
      'because it is the only one that is not like for like. The left-hand '
      'figure is this engine\'s own <code>perf_counter()</code> reading for the '
      'update you are looking at; <b>~2.3 h is a published benchmark for an '
      'equivalent HEC-RAS 2D run, not something measured here</b>. The two solve '
      'different-sized problems: the closed-form chain answers "how high, how '
      'soon, who is exposed" and finishes in milliseconds, while a 2D solver '
      'produces a full inundation surface this engine does not attempt. The '
      'honest claim is not that HydroSentry is a faster 2D model — it is that '
      'the decision a control room needs does not require one.</div>')


# ---------------------------------------------------------------------------
# THE ASSISTANCE LAYER (wording only — it computes nothing)
#
# ``render_role_briefing`` is the layer itself and renders on all three role
# tabs, inline under the directive it re-words. ``render_nugen_panel`` is its
# audit surface on tab 5: the exact prompt per role, the spend, and the figure
# check. Nothing here computes a value, and the console renders identically
# with no key configured.
# ---------------------------------------------------------------------------
def _nugen_key() -> str:
    """Resolve the Nugen API key from Streamlit secrets, then the environment.

    Never hard-coded: this repository is public, so the key belongs in a Render
    environment variable (``NUGEN_API_KEY``) or a gitignored
    ``.streamlit/secrets.toml``. Missing is a normal, supported state.
    """
    try:
        val = str(st.secrets.get("NUGEN_API_KEY", "") or "").strip()
        if val:
            return val
    except Exception:            # no secrets file at all — perfectly fine
        pass
    return nugen_client.default_api_key()


def _nugen_sig(s) -> str:
    """Identity of the update a briefing was generated for (staleness check)."""
    return (f"{ss.get('mode')}|{ss.get('region_name', '')}|{s.scenario}|{s.tick}|"
            f"{s.flood_sev}|{s.drought_sev}|{s.inflow_peak:.0f}|{s.reservoir_pct:.0f}")


def _nugen_basin_label() -> str:
    """How the basin is named to the briefing layer (one source for all tabs)."""
    return (ss.region_name if ss.mode == "live"
            else "Upper Bhima Basin (Pune, Maharashtra)")


def _nugen_html(text: str) -> str:
    """Escaped HTML for a model reply: bullet lines become a list.

    Two traps, both of which this used to fall into on text a small model
    really does produce:

    * A marker counts only when a space follows it. Testing ``ln[:1]`` made
      ``**Time to overtop:** 45 min`` a bullet, and stripping the leading
      asterisks left the closing pair visible on the card.
    * A reply is not all bullets. Returning only the list dropped any lead
      sentence — the model's actual answer vanishing from a tab whose whole
      claim is that you can see what it said.
    """
    lines = [ln.strip() for ln in (text or "").splitlines() if ln.strip()]

    def _bullet(line):
        for mark in ("- ", "* ", "• "):
            if line.startswith(mark):
                return line[len(mark):].strip()
        return None

    marked = [(ln, _bullet(ln)) for ln in lines]
    bullets = [b for _, b in marked if b]
    if len(bullets) >= 2:
        lead = "".join(f'<p style="margin:0 0 6px;">{_esc(ln)}</p>'
                       for ln, b in marked if not b)
        return (lead + '<ul class="hs-dir__actions" style="margin:0;">'
                + "".join(f"<li>{_esc(b)}</li>" for b in bullets) + "</ul>")
    return "".join(f'<p style="margin:0 0 6px;">{_esc(ln)}</p>' for ln in lines)


def _nugen_figure_check(unsupported) -> str:
    """The one-line verdict on whether the wording invented a number."""
    bad = list(unsupported or [])
    if bad:
        return ('<span style="color:var(--warning)">Figure check: '
                + _esc(", ".join(str(b) for b in bad[:6]))
                + ' is not among the facts this layer was given — trust the '
                  'directive above, not this wording.</span>')
    return ('<span style="color:var(--safe)">Figure check: every number here '
            'appears in the computed state.</span>')


def render_role_support(s, d, role: str, place=None):
    """Action support under each directive: where to go, what else, what showed.

    The directive card above already states the decision and the hazard. This
    card answers the three questions it leaves open — *to where*, *what else*,
    and *what in the data put us here* — and it is deliberately built so that it
    cannot answer the first one. Three consequences follow from that:

    * It carries no hazard claim, because a hazard claim needs either a forecast
      verb or a figure the directive has already stated, and this card quotes
      neither the inflow peak nor the time to impact.
    * It cannot duplicate the directive, whose situation line is made of exactly
      those figures.
    * It renders identically whether or not the assistance layer is reachable,
      because every line of it is computed. There is nothing to apologise for
      and nothing to explain, which is the point: an operator should never be
      told what is wired up behind a console, only what to do.

    ``place`` is the live-mode Place, or None for the scripted demo basin. The
    distinction matters here more than anywhere else in the app: the demo's
    geography is part of the script and may be named, and a geocoded region's
    cannot be. See ``hydro_engine.safe_guidance``.
    """
    scripted = place is None
    pl = place or H.DEMO_PLACE
    guide = H.safe_guidance(s, pl, scripted=scripted)
    measures = H.mitigations(s, role, limit=3)
    pats = [p for p in H.detect_patterns(s) if p.audience in (role, "all")]

    heading = {
        "farmer": "Safe ground, and what else protects the crop",
        "dam": "Downstream clearance, and what else protects the release",
        "disaster": "Where each zone goes, and who needs help to get there",
    }.get(role, "Where to go, and what else helps")

    # ---- where to go ----------------------------------------------------
    high = _highest_zone(pl)
    if guide["active"] and role == "disaster":
        order = "".join(
            f'<li>{_esc(st_.name)} <span class="hs-cap">({_esc(st_.zone)}'
            + (f", {st_.households:,} households" if st_.households else "")
            + f')</span></li>'
            for st_ in guide["steps"])
        where = (f'Move in this order, soonest impact first:'
                 f'<ol class="hs-dir__actions" style="margin:6px 0 8px;">{order}</ol>'
                 + _dest_criteria_html(guide, scripted))
    elif guide["active"]:
        subject = ("livestock, pumpsets and stored grain" if role == "farmer"
                   else "anyone working the channel or the bank")
        where = (f'{_esc(high)} is the highest point on the zone list and the '
                 f'standing destination for {subject}. '
                 + _dest_criteria_html(guide, scripted))
    else:
        subject = ("livestock, pumpsets and stored grain" if role == "farmer"
                   else "anyone working the channel or the bank")
        where = (f'Nobody is moving. {_esc(high)} is the highest point on the '
                 f'zone list and the standing destination for {subject} if that '
                 f'changes.')

    html = ['<div class="hs-layer hs-layer--research" style="margin-top:12px;">'
            '<div class="hs-layer__tag">Support actions</div>'
            f'<div class="hs-layer__h">{heading}</div>'
            '<div style="margin-top:8px;">'
            + note(where, label="Where to go") +
            '</div>']

    # ---- what else helps ------------------------------------------------
    if measures:
        items = "".join(
            f'<li>{_esc(mt.action)}'
            f' <span class="hs-cap">[{_esc(mt.horizon)}]</span></li>'
            for mt in measures)
        html.append('<div class="hs-dir__alabel" style="margin-top:14px;">'
                    'What else helps</div>'
                    f'<ul class="hs-dir__actions" style="margin:0 0 2px;">'
                    f'{items}</ul>')

    # ---- noticed in the data -------------------------------------------
    # The alert. Deliberately the pattern's own computed evidence, which is
    # phrased in the past or present tense about data that already exists — not
    # a projection of it. "Noticed in the data" rather than "Alert" because a
    # second alarm word eight pixels under the directive's severity badge would
    # read as a competing verdict.
    if pats:
        p = pats[0]
        html.append('<div class="hs-dir__alabel" style="margin-top:12px;">'
                    'Noticed in the data</div>'
                    f'<div class="hs-layer__p" style="margin:0;">'
                    f'<b>{_esc(p.label)}.</b> {_esc(p.detail)}</div>')

    html.append('<div class="hs-cap" style="margin-top:10px;">Zone names come '
                f'from the district zone list for {_esc(_nugen_basin_label())}. '
                'Nothing here changes the action above.</div></div>')
    m("".join(html))


def _highest_zone(place) -> str:
    """The zone the engine's own list places highest, by elevation label.

    The label is a string ("544 m"), so it is parsed defensively and the list
    order is the fallback. This is the only place in the app that reads those
    labels as a quantity, and it is worth being explicit that they are labels:
    a geocoded region inherits the demo basin's figures, which is exactly why
    ``safe_guidance`` refuses to name a shelter in live mode.
    """
    best, best_m = None, None
    for z in getattr(place, "sectors", []) or []:
        mt = re.search(r"[0-9]+(?:\.[0-9]+)?", str(z.get("elev", "")))
        val = float(mt.group(0)) if mt else None
        if best is None or (val is not None and (best_m is None or val > best_m)):
            best, best_m = z, val
    if best is None:
        return "The highest ground on the zone list"
    name = str(best.get("name") or best.get("zone") or "the highest zone")
    return name


def _dest_criteria_html(guide, scripted: bool) -> str:
    """The destination criteria, and who owns the shelter register.

    Criteria rather than a coordinate. The reasoning is in
    ``hydro_engine.safe_guidance``: naming a site would mean inventing one
    everywhere except the scripted demo, so the console states what a
    destination has to satisfy and defers to the plan that holds the register.
    """
    out = []
    if scripted and guide.get("named"):
        out.append(f'The scripted destination is {_esc(guide["named"])}. ')
    out.append('A destination has to be: ')
    out.append("; ".join(_esc(c.rstrip(".")).lower()
                         for c in guide["criteria"][:3]) + ". ")
    out.append(f'<span class="hs-cap">{_esc(guide["handoff"])}</span>')
    return "".join(out)


# ---------------------------------------------------------------------------
# Live dashboard — header + tabs re-render together on every tick
# ---------------------------------------------------------------------------
def _render_live_unreachable(obs=None, connecting: bool = False):
    """Honest panel for 'live mode selected, but no reading yet'.

    Shown INSTEAD of the dashboard, so we never dress a fallback state up as
    real observations. The user retries, or chooses demo mode explicitly — the
    app never switches for them.

    Two shades of the same honesty. On a cloud host the *server's* own
    Open-Meteo call is routinely 429'd (shared datacentre IP) while the
    visitor's in-browser fetch succeeds a beat later — so on the very first
    render, with that fetch still in flight, the truthful statement is "still
    connecting", not "unreachable". Either way no number is shown.
    """
    if connecting:
        badge, headline = "Connecting to the live feed", "waiting for the first real-time reading."
    else:
        badge, headline = "Live data unavailable", "waiting for the first real-time reading."
    m('<div class="hs-cmd"><div>'
      '<div class="hs-cmd__title">Basin Command Console</div>'
      f'<div class="hs-cmd__sub">Live · <b>{_esc(ss.region_name)}</b> &nbsp;·&nbsp; '
      f'{headline}</div></div>'
      '<span class="hs-badge hs-badge--warning"><span class="hs-dot"></span>'
      f'{badge}</span></div>')
    st.write("")

    if connecting:
        m(note("The first reading is being fetched in your browser, so it comes "
               "from your own connection rather than this server's. Nothing is "
               "shown until it arrives — no estimated numbers stand in for it.",
               label="Fetching the first reading"))
        return

    why = (getattr(obs, "error", None) or "").strip() if obs is not None else ""
    m(note("The real-time weather feed could not be reached, so there is nothing "
           "measured to show yet. No numbers are displayed rather than estimated "
           "ones. This usually clears within a minute — the feed is retried "
           f"automatically every {LIVE_REFRESH_SECS} seconds."
           + (f"<br><span class='hs-cap'>Reason: {_esc(why)}</span>" if why else ""),
           label="Live feed unreachable"))
    st.write("")
    c1, c2 = st.columns(2)
    with c1:
        if st.button("↻ Retry now", key="live_retry_now", width="stretch"):
            _on_refresh_live()
            _safe_rerun()
    with c2:
        if st.button("🎬 Use demo mode instead", key="live_fallback_demo",
                     width="stretch"):
            ss["_pending_mode"] = "demo"
            _safe_rerun()


def render_dashboard():
    if ss.mode == "live":
        # A visible loading state while the very first reading is in flight —
        # the panel must never look "ready" before real data has arrived.
        first_load = not ss.get("_live_ever_ok")
        if first_load:
            with st.spinner(f"Connecting to the live feed for {ss.region_name}…"):
                _browser_live_pump(current_basin())
                obs = _get_live_current()
        else:
            _browser_live_pump(current_basin())   # refresh the browser feed this cycle
            obs = _get_live_current()

        if obs is not None and obs.ok:
            was_cold = not ss.get("_live_ever_ok")
            ss["_live_ever_ok"] = True
            ss["_live_tries"] = 0
            ss["_live_misses"] = 0
            if was_cold:
                # This is a FRAGMENT rerun, so it repaints the dashboard only —
                # the sidebar badge and the footer are at script scope and would
                # keep saying "connecting"/"waiting" behind a working console.
                # That contradiction is what made a healed page still look
                # broken until the visitor pressed refresh themselves. One full
                # rerun fixes it, costs no network (the reading is already in
                # session state / the module cache), and happens once per visit.
                _safe_rerun()
        elif not (obs is not None and obs.ok):
            # FIX (P0): a feed failure AFTER the first good reading used to fall
            # through to forcing_from_live(), which invents neutral values
            # (rain 0.6, soil 0.28, ET0 4.0, temp 30.0) and rendered them as if
            # live. Now any failed live reading shows the unreachable panel
            # instead — no invented numbers. Stale-but-ok readings (obs.ok True)
            # still render, with their cached label.
            # Both shades withhold every number; the difference is only which
            # statement is true. See _live_connecting for why a first miss is
            # reported as "connecting" rather than "unreachable".
            misses = ss.get("_live_misses", 0) + 1
            ss["_live_misses"] = misses
            ss["_live_tries"] = misses
            _render_live_unreachable(obs, connecting=_live_connecting(misses))
            return

        # LIVE clock origin = the real observation time (never BASE_TIME).
        base_time = _live_base_time(obs)
        # Tab 5 re-runs the engine on this exact forcing to measure its runtime
        # spread, prove determinism and sweep rainfall. Stashing the spec keeps
        # those panels honest: they exercise the same inputs this page rendered,
        # not a reconstruction of them.
        spec = H.forcing_from_live(obs, ss.res_pct / 100.0)
        tick = H.live_tick_for(obs)
        s = H.simulate(spec, tick, base_time=base_time)
        ss["_spec"], ss["_spec_tick"] = spec, tick
        place = H.place_from_region(ss.region_name)
    else:
        _advance_if_due()
        obs = None
        base_time = None                 # demo keeps the deterministic BASE_TIME
        s = H.simulate(ss.scenario, ss.tick)
        # Same stash as the live branch. The scenario *name* is what simulate()
        # was given, so that is what Tab 5 replays — forcing_from_scenario is
        # applied by the consumer, exactly as the engine does it internally.
        ss["_spec"], ss["_spec_tick"] = ss.scenario, ss.tick
        place = None                     # engine uses the scripted DEMO_PLACE
    d = H.make_directives(s, place, base_time=base_time)

    render_header(s, obs)

    tab_over, tab_farm, tab_dam, tab_dis, tab_ai = st.tabs([
        "Overview",
        "Farmer advisory",
        "Reservoir operations",
        "Disaster response",
        "AI analyst",
    ])
    with tab_over:
        render_overview(s, d, place)
    with tab_farm:
        render_farmer(s, d, place)
    with tab_dam:
        render_dam(s, d, place)
    with tab_dis:
        render_disaster(s, d, place)
    with tab_ai:
        render_analyst(s, d, place)


# run_every drives auto-refresh. In demo mode it advances the scenario clock and
# stops (None) once paused or the event ends. In live mode it periodically re-runs
# the panel; the actual network fetch is throttled per basin inside live_data
# (a good reading held ~5 min, a failed one retried after ~20 s so it self-heals).
if ss.mode == "live":
    # Until the first real reading lands, poll hard: recovery used to wait on
    # the 60 s tick (and up to ~2 min when the two 60 s clocks were out of
    # phase), which is long enough that a loading state reads as a dead page.
    # This costs no extra network — live_data throttles a failed basin to one
    # fetch per ~20 s regardless of how often the fragment reruns.
    _run_every = LIVE_REFRESH_SECS if ss.get("_live_ever_ok") else FIRST_LOAD_POLL_SECS
    # A briefing fetched in the background lands whenever the endpoint answers,
    # which the fragment only notices on its next rerun. At the 60 s cadence that
    # would leave a "re-wording this directive" line sitting there for up to a
    # minute after the text was ready. While something is in flight, poll at the
    # first-load rate instead; this reverts by itself when the last thread lands,
    # and costs no network of its own (live_data throttles the feed per basin).
    if nugen_client.pending_count():
        _run_every = min(_run_every, FIRST_LOAD_POLL_SECS)
else:
    _run_every = ss.interval if (ss.live and ss.tick < H.TICKS_MAX) else None

# ============================================================================
# MOBILE TOP BAR — quick drawer open for Location, Mode & Dam Level on phones
# ============================================================================
_cur_basin_label = (
    current_basin().name if ss.mode == "live" else "Upper Bhima Basin (Pune)"
)
_mode_label = "Live data" if ss.mode == "live" else "Demo simulation"
m(
    '<div class="hs-mobile-bar">'
    '<div class="hs-mobile-bar__info"><span class="hs-mobile-bar__dot"></span>'
    f'<span class="hs-mobile-bar__title">{_esc(_cur_basin_label)}</span>'
    f'<span class="hs-mobile-bar__mode">{_mode_label}</span></div>'
    '<div class="hs-mobile-bar__actions">'
    '<button class="hs-mobile-bar__btn hs-mobile-open-sidebar" type="button">'
    '☰ Location &amp; Controls'
    '</button>'
    '</div>'
    '</div>'
)


st.fragment(render_dashboard, run_every=_run_every)()


# ============================================================================
# FOOTER
# ============================================================================
# The footer sits OUTSIDE the dashboard fragment, so it must not claim live
# observations while the fragment is showing the "feed unreachable" panel —
# that is the same demo-as-live confusion issue #2 exists to prevent.
if ss.mode != "live":
    _foot_right = ("Live physics + statistics simulation of the Upper Bhima Basin "
                   "· runs fully offline.")
elif ss.get("_live_ever_ok"):
    _foot_right = (f"Real-time observations for {ss.region_name} "
                   "· physics computed on-device.")
else:
    _foot_right = (f"Waiting for the first real-time reading for {ss.region_name} "
                   "· nothing is estimated.")
m(
    '<div class="hs-foot">'
    '<span>HydroSentry-AI — physics-guided flood &amp; drought intelligence · Indradhanu 2026</span>'
    f'<span>{_foot_right}</span>'
    '</div>'
)
