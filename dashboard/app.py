"""Streamlit dashboard for Climate Mesh.

Eight tabs (Live Map, Network Overview, Node Detail, AI Explainability,
Evidence & Validation, Hardware Readiness, Project Summary, Real events). The dashboard is
a pure *reader* of the shared SQLite database — the engine process (``run.py``)
writes; this displays. Data-source labels and the active mode are shown
prominently so nobody mistakes simulated or API data for physical-sensor data.
"""

from __future__ import annotations

import json
import os
import sqlite3
import sys
from contextlib import contextmanager
from datetime import datetime
from html import escape
from pathlib import Path

import pandas as pd
import plotly.express as px
import streamlit as st
import streamlit.components.v1 as components

sys.path.insert(0, str(Path(__file__).parent.parent))

from backend.playbooks import playbook_for
from backend.risk_engine import alert_type_for
from config.nodes import NODES
from dashboard.accessibility import (
    PALETTES, read_aloud_html, sms_alert, spoken_summary,
)
from dashboard.formatting import (
    age_phrase, age_seconds, corroboration_line, database_trouble, headline, mark_old,
    measured_line, name_list, no_reading_line,
    node_name as _node_name,
    NO_READING, OLD_AFTER_S, UNREAD, score_text, shown_band, shown_why, without_a_reading,
    without_an_answer,
)
from dashboard.leaf_panel import leaf_panel, read_status as read_leaf_status
from dashboard.badges import (
    effective_source_from_readings, quality_badge_html, source_badge_html,
    source_label, sources_legend_html,
)
from dashboard.risk_map import BASEMAP, risk_map
from dashboard.theme import (
    ACCENT, band_html, configure_charts, dashboard_css, lost_page_html,
)
from data.database import (
    DB_PATH, close, count_rows, get_alerts, get_latest_readings_per_node, get_latest_run_meta,
    get_node_history, get_risk_scores, init_db,
)
from data.quality import check_database, origin_at
from sensors import daqi
from sensors.hardware_status import detect
from simulation.scenarios import SCENARIO_INFO, SCENARIOS

DEMO_CONTROL_PATH = Path(__file__).parent.parent / "data" / "demo_control.json"

st.set_page_config(page_title="Climate Mesh", layout="wide")
configure_charts()

# Compact source names for the narrow sidebar table; the full labels are in
# the badges above the tabs.
SHORT_SOURCE = {"hardware": "Sensor", "api": "API", "demo": "Twin",
                "simulation": "Sim", "archive": "Archive"}
# The two bands that mean somebody should do something.
ACTING_LEVELS = ("WARNING", "CRITICAL")
# Shown for a node whose reading has arrived but whose risk row has not.
SAFE_UNSCORED = "—"


def _come_back(seconds: int = 2) -> None:
    """Let the browser ask for the page again after so many seconds.

    Streamlit takes what an earlier run drew off the screen only when a run ends.
    With "sleep, then rerun" none ever did, and an old "all clear" could stay
    below the words that the database is damaged. A new run of the page cancels
    what was asked before it.
    """
    if not st.session_state["auto_refresh"]:
        return
    asked: list[bool] = []

    @st.fragment(run_every=seconds)
    def again() -> None:
        if asked:                  # the first call is part of this run
            st.rerun()
        asked.append(True)
    again()


@contextmanager
def _database():
    """Read the database in here; when that fails, the page ends with what to do about it.

    Every read comes before anything is drawn. The page is drawn from top to
    bottom, so one that fails further down would leave "all clear" standing above it.
    """
    try:
        yield
    except (sqlite3.Error, UnicodeError) as problem:
        close()                    # an open file cannot be deleted on Windows
        st.error("**{}** {}".format(*database_trouble(
            problem, Path(os.environ.get("CLIMATE_MESH_DB", DB_PATH)).name)))
        # What the reader chose is not drawn now, and Streamlit forgets what is not drawn.
        st.session_state["chosen"] = {
            key: st.session_state[key] for key in
            ("cb_safe", "large_text", "auto_refresh", "node_detail") if key in st.session_state}
        _come_back()
        st.stop()


def _write_scenario(scenario: str) -> None:
    DEMO_CONTROL_PATH.parent.mkdir(parents=True, exist_ok=True)
    DEMO_CONTROL_PATH.write_text(json.dumps({"scenario": scenario}))


def _active_scenario() -> str:
    """Read the active scenario from the control file, or fall back to normal.

    Only an object whose "scenario" names something we actually know is
    honoured, so a stale or hand-edited control file cannot put an unknown
    scenario in front of the picker, or crash the tab that reads it.
    """
    try:
        if DEMO_CONTROL_PATH.exists():
            control = json.loads(DEMO_CONTROL_PATH.read_text())
            if isinstance(control, dict):
                scenario = control.get("scenario")
                if isinstance(scenario, str) and scenario in SCENARIOS:
                    return scenario
    except (ValueError, OSError, RecursionError):      # no JSON, no text at all, or no file to read
        pass
    return "normal"


def _local_hms(ts: str) -> str:
    """Render a stored UTC ISO timestamp as local wall-clock HH:MM:SS.

    Rows are stored in UTC; a judge in the UK during BST would otherwise see
    every alert stamped an hour early with nothing to explain why.
    """
    try:
        return datetime.fromisoformat(ts).astimezone().strftime("%H:%M:%S")
    except (TypeError, ValueError):
        return str(ts)


def _column(df: pd.DataFrame, name: str, default):
    """``df[name]`` if the column survived the merge, else a constant column."""
    if name in df.columns:
        return df[name].fillna(default)
    return pd.Series([default] * len(df), index=df.index)


def _corroboration_line(row) -> str:
    """:func:`corroboration_line` for a risk row from the database."""
    return corroboration_line(row.get("corroboration"),
                              row.get("correlated_count"), row.get("mesh_degree"))


def _by_risk(frame: pd.DataFrame) -> pd.DataFrame:
    """Highest score first, ties by node id, with a stable sort, so every panel
    that names "the worst node" names the same one (pandas' default quicksort
    orders ties arbitrarily, which differed between x86 and Arm)."""
    return frame.sort_values(["score", "node_id"], ascending=[False, True], kind="stable")


def _act_now(merged: pd.DataFrame) -> None:
    """The one message of the first screen: where, how bad, what to do, and why."""
    acting = _by_risk(merged[merged["level"].isin(ACTING_LEVELS)])
    panel = st.container(border=True)
    if acting.empty:
        highest = _by_risk(merged).iloc[0]
        if without_an_answer(merged.to_dict("records")):
            panel.info("No node with a good reading is at WARNING or CRITICAL.")
        else:
            panel.success("**Nothing to act on.** No node is at WARNING or CRITICAL.")
        panel.markdown(
            f"Highest risk: {_node_name(highest['node_id'])}, {score_text(highest['score'])} "
            f"{band_html(highest['shown'], colours)}", unsafe_allow_html=True)
        return
    top = acting.iloc[0]
    # Derived from the risk row, never from the alert log: the log is only the
    # newest rows, so a storm elsewhere used to push this node's sensor-check out
    # of the window and the panel fell back to the hazard it had just damped.
    hazard = alert_type_for(top)
    panel.markdown(
        '<p class="act-title" role="heading" aria-level="2">Act now: '
        f"{escape(headline(hazard, _node_name(top['node_id'])))}</p>"
        f'<p class="act-score">{score_text(top["score"])} {band_html(top["shown"], colours)}</p>'
        f'<p class="act-source">{source_badge_html(top["source"])}'
        f"{quality_badge_html(top['quality_flag'])}</p>",
        unsafe_allow_html=True)
    note = _corroboration_line(top)
    if note:
        panel.markdown(note)
    steps = playbook_for(hazard)
    if steps:
        panel.markdown("**What to do**\n\n"
                       + "\n".join(f"{i}. {step}" for i, step in enumerate(steps, 1)))
    if top.get("explanation"):
        panel.markdown(f"**Why:** {shown_why(top)}")
    others = acting.iloc[1:]
    if not others.empty:
        names = ", ".join(
            f"{_node_name(r['node_id'])} ({score_text(r['score']).split('/')[0]} "
            f"{r['shown']})" for _, r in others.head(5).iterrows())
        more = "" if len(others) <= 5 else f", and {len(others) - 5} more"
        panel.caption(f"Also above the action threshold: {names}{more}. "
                      "**Node Detail** has the full breakdown of each.")


# --- Load data ------------------------------------------------------------
for _key, _value in st.session_state.pop("chosen", {}).items():
    st.session_state[_key] = _value
st.session_state.setdefault("auto_refresh", True)
# Set before anything can break: a page that stops half way down must look again too,
# or the "all clear" at its top would stand there while the water rises.
_come_back(10)
with _database():
    init_db()
    check_database()
    readings = get_latest_readings_per_node()
    risks = get_risk_scores()
    alerts = [dict(a, data=origin_at(a["node_id"], a["timestamp"])["quality_flag"])
              for a in get_alerts(limit=12)]
    run_meta = get_latest_run_meta() or {}
    stored = {table: count_rows(table) for table in ("sensor_readings", "risk_scores", "alerts")}
readings = mark_old(readings, risks)
# A place without any row is listed too: nobody speaks for it.
_absent = [{"node_id": n["node_id"], "quality_flag": "missing"} for n in NODES
           if n["node_id"] not in {r["node_id"] for r in readings}]
# The Pico 2 W leaf node's latest poll, written by the engine (docs/leaf_node.md).
leaf_status = read_leaf_status()
leaf_node_id = (leaf_status or {}).get("node_id")

readings_df = pd.DataFrame(readings) if readings else pd.DataFrame()
risks_df = pd.DataFrame(risks) if risks else pd.DataFrame()
if not risks_df.empty:
    # The level as the screen must say it: never SAFE where nobody measured.
    _quality = {r["node_id"]: r["quality_flag"] for r in readings}
    risks_df["shown"] = [shown_band(level, _quality.get(node, "missing"))
                         for node, level in zip(risks_df["node_id"], risks_df["level"])]

merged = pd.DataFrame()
if not readings_df.empty and not risks_df.empty:
    merged = readings_df.merge(
        risks_df[[c for c in
                  ["node_id", "score", "level", "shown", "anomaly_score", "ai_multiplier",
                   "mesh_multiplier", "correlated", "corroboration", "dominant_hazard",
                   "mesh_degree", "correlated_count",
                   "temp_sub", "humidity_sub", "aqi_sub", "water_sub", "wind_sub",
                   "pressure_sub", "explanation", "top_factors"]
                  if c in risks_df.columns]],
        on="node_id", how="left",
    )
    # A left join leaves NaN for any node whose risk row has not been written
    # yet -- the state the database is in between insert_readings and the first
    # insert_risk_score, every tick. Plotly refuses a NaN marker size and takes
    # the whole page down with it, so unscored nodes are shown as zero.
    merged["score"] = merged["score"].fillna(0.0)
    merged["level"] = merged["level"].fillna(SAFE_UNSCORED)
    merged["shown"] = merged["shown"].fillna(SAFE_UNSCORED)

# The place that Node Detail shows: the reader's choice, at the first look the worst one.
history: list[dict] = []
if not readings_df.empty:
    _choices = sorted(readings_df["node_id"])
    if st.session_state.get("node_detail") not in _choices:
        st.session_state["node_detail"] = (_by_risk(merged).iloc[0]["node_id"]
                                           if not merged.empty else _choices[0])
    with _database():
        history = get_node_history(st.session_state["node_detail"], minutes=10)

sources_present = sorted(readings_df["source"].unique()) if not readings_df.empty else []
mode = run_meta.get("mode", "simulation")
active_scenario = _active_scenario()

# Everything was read, so from here on the page may say "all clear": for a short time only.
st.markdown(lost_page_html(datetime.now().strftime("%H:%M:%S"), st.session_state["auto_refresh"]),
            unsafe_allow_html=True)

# --- Header + mode banner -------------------------------------------------
st.title("Climate Mesh")
_scenario_label = SCENARIO_INFO.get(active_scenario, {}).get("label", active_scenario)
_good = len(readings) - len(without_a_reading(readings))
_status = [f"{mode} mode",
           f"{_good}/{len(NODES)} nodes" + ("" if _good == len(NODES) else " with a good reading")]
if {"demo", "simulation"} & set(sources_present):
    _status.insert(1, f"scenario: {_scenario_label}")
if not readings_df.empty:
    _newest = max(readings_df["timestamp"], default=None)
    _age = age_seconds(_newest) if _newest else None
    if _age is not None:
        _status.append(f"readings updated **{_local_hms(_newest)}** ({age_phrase(_age)})")
    st.markdown(f"**{measured_line(readings)}** "
                + sources_legend_html(sources_present)
                + "".join(quality_badge_html(q)
                          for q in sorted(readings_df["quality_flag"].unique())),
                unsafe_allow_html=True)
    if _age is not None and _age > OLD_AFTER_S:
        st.warning(" · ".join(_status) + " — this is older than two minutes. Check the "
                   "engine (`run.py`) is still running before acting on it.")
    else:
        st.caption(" · ".join(_status))
        _quiet = no_reading_line([*readings, *_absent])
        if _quiet:
            st.warning(_quiet)

if readings_df.empty:
    st.warning("No data yet. Start the engine in another terminal:  "
               "`python run.py --mode demo --scenario flood --judge-mode`")

# --- Sidebar --------------------------------------------------------------
with st.sidebar:
    st.header("Scenario controls")
    cols = st.columns(2)
    for i, sc in enumerate(SCENARIOS):
        if cols[i % 2].button(SCENARIO_INFO[sc]["label"], use_container_width=True,
                              type="primary" if sc == active_scenario else "secondary"):
            _write_scenario(sc)
            st.rerun()
    st.caption(f"**{SCENARIO_INFO[active_scenario]['label']}:** "
               f"{SCENARIO_INFO[active_scenario]['blurb']} A scenario changes simulated "
               "values only, never a live or a measured one.")
    st.divider()
    st.header("Nodes")
    if not risks_df.empty:
        _src_by_node = (dict(zip(readings_df["node_id"], readings_df["source"]))
                        if not readings_df.empty else {})
        node_table = pd.DataFrame([
            {"Node": _node_name(row["node_id"]),
             "Score": int(float(row["score"])), "Band": row["shown"],
             "Source": SHORT_SOURCE.get(_src_by_node.get(row["node_id"]), "Unknown")}
            for _, row in _by_risk(risks_df).iterrows()
        ])
        st.dataframe(node_table, hide_index=True, use_container_width=True,
                     height=35 * (len(node_table) + 1) + 3,
                     column_config={
                         "Score": st.column_config.NumberColumn("Score", format="%d"),
                     })
        st.caption("Source: Sensor = physical sensor, API = live API, Twin = digital "
                   "twin (demo), Sim = offline simulation, Archive = recorded data.")
    else:
        st.info("Waiting for data…")
    st.divider()
    st.header("Accessibility")
    cb_safe = st.checkbox("Colour-blind safe colours", value=False, key="cb_safe")
    large_text = st.checkbox("Larger text", value=False, key="large_text")
    colours = PALETTES["colour-blind safe" if cb_safe else "standard"]
    st.checkbox("Auto-refresh (2s)", key="auto_refresh")
    st.caption("Climate Mesh · honest by design")

st.markdown(dashboard_css(large_text), unsafe_allow_html=True)

# --- Tabs -----------------------------------------------------------------
tabs = st.tabs([
    "Live Map", "Network Overview", "Node Detail", "AI Explainability",
    "Evidence & Validation", "Hardware Readiness", "Project Summary",
    "Real events",
])

# === LIVE MAP =============================================================
with tabs[0]:
    if not merged.empty:
        _rows = merged.to_dict("records")
        _spoken = spoken_summary([*_rows, *_absent])
        _acting = _by_risk(merged[merged["level"].isin(ACTING_LEVELS)])
        _focus = None if _acting.empty else _acting.iloc[0]["node_id"]
        map_side, message_side = st.columns([2, 1], gap="medium")
        with map_side:
            st.markdown(risk_map(_rows, colours, _focus, _spoken),
                        unsafe_allow_html=True)
            st.caption("Point at a place for its score, main hazard, source and data quality. "
                       "The places are landmarks chosen for illustration, not deployed sensors. "
                       f"{BASEMAP['credit']}.")
        with message_side:
            _act_now(merged)
        aloud, message = st.columns([1, 2], gap="medium")
        with aloud:
            components.html(read_aloud_html(_spoken), height=70)
        with message, st.expander("Text-message alert (preview)"):
            if _acting.empty:
                st.write("No place with a good reading needs an alert."
                         if without_an_answer(_rows) else "No place currently needs an alert.")
            else:
                _sms = sms_alert(_acting.iloc[0].to_dict())
                st.code(_sms, language=None, wrap_lines=True)
                st.caption(f"{len(_sms)} characters out of 160.")
            st.caption("Nothing is sent. This previews what a receptionist's phone would get.")
    else:
        st.info("Map appears once the engine is running.")

# === NETWORK OVERVIEW =====================================================
with tabs[1]:
    if not merged.empty:
        avg_risk = risks_df["score"].mean()
        highest = risks_df.iloc[0]
        # "Active" = nodes currently at WARNING or CRITICAL, not a count of the
        # alert log (which grows every cooldown window while a scenario runs).
        active_alerts = int(risks_df["level"].isin(["WARNING", "CRITICAL"]).sum())
        m1, m2, m3, m4 = st.columns([11, 13, 9, 17])       # the last one is a long value
        m1.metric("Average risk", f"{avg_risk:.1f}/100")
        m2.metric(f"Highest-risk node · {highest['score']:.0f}/100",
                  _node_name(highest["node_id"]))
        m3.metric("Active alerts", active_alerts)
        _worst_air = daqi.clamp_index(readings_df["air_quality"].max())
        m4.metric("Avg temp / highest air quality index",
                  f"{readings_df['temperature'].mean():.1f}°C / "
                  f"{_worst_air} of 10 ({daqi.band(_worst_air)})")
        st.markdown("**Network data provenance:** "
                    + sources_legend_html(sorted(readings_df["source"].unique()))
                    + "&nbsp;&nbsp;"
                    + "".join(quality_badge_html(q)
                              for q in sorted(readings_df["quality_flag"].unique())),
                    unsafe_allow_html=True)

        # A place counts as SAFE only with a good reading; the five numbers add up to all.
        _counted = risks_df["level"].where(risks_df["shown"] != NO_READING, NO_READING)
        counts = _counted.value_counts().reindex([*colours, NO_READING], fill_value=0)
        for column, band in zip(st.columns(5), counts.index):
            with column:
                st.markdown(band_html(band, colours), unsafe_allow_html=True)
                st.metric(f"{band} nodes", int(counts[band]), label_visibility="collapsed")

        _unread = without_a_reading(readings)
        if _unread:
            st.caption(f"No good reading now: {name_list(_unread)}. The averages, scores and "
                       "bars on this page use old or estimated values there.")

        cc1, cc2 = st.columns([2, 1])
        with cc1:
            st.subheader("Risk by node")
            # Place names, as on the map and in the sidebar, and one colour per
            # band, so a bar's colour and the dashed thresholds always agree.
            by_node = risks_df.sort_values("score").assign(
                node=lambda d: d["node_id"].map(_node_name) + [
                    " (no reading)" if s == NO_READING else s.removeprefix(lv)
                    for s, lv in zip(d["shown"], d["level"])],
                level=lambda d: d["level"].where(d["shown"] != NO_READING, NO_READING))
            bar = px.bar(by_node, x="score", y="node", orientation="h", color="level",
                         color_discrete_map={**colours, NO_READING: "#697580"},
                         category_orders={"level": [*list(colours)[::-1], NO_READING]},
                         labels={"node": "", "score": "Risk score (0–100)", "level": "Band"})
            bar.update_yaxes(categoryorder="array", categoryarray=list(by_node["node"]))
            bar.update_xaxes(range=[0, 100])
            bar.add_vline(x=60, line_dash="dash", line_color=colours["WARNING"],
                          annotation=dict(text="WARNING 60", y=1.09, yref="paper", showarrow=False,
                                          font=dict(size=10, color=colours["WARNING"])))
            bar.add_vline(x=80, line_dash="dash", line_color=colours["CRITICAL"],
                          annotation=dict(text="CRITICAL 80", y=1.03, yref="paper", showarrow=False,
                                          font=dict(size=10, color=colours["CRITICAL"])))
            # the two threshold labels sit on separate rows: 60 and 80 are too close for one
            bar.update_layout(height=470, margin=dict(t=44, b=10))
            st.plotly_chart(bar, use_container_width=True, theme=None)
        with cc2:
            st.subheader("Weather / air quality summary")
            st.metric("Humidity", f"{readings_df['humidity'].mean():.0f}%")
            st.metric("Wind", f"{readings_df['wind_speed'].mean():.1f} m/s")
            st.metric("Pressure", f"{readings_df['barometric_pressure'].mean():.0f} hPa")

        st.subheader("Recent alerts")
        if alerts:
            st.dataframe(pd.DataFrame([
                {"Time": _local_hms(a["timestamp"]), "Node": _node_name(a["node_id"]),
                 "Severity": a["severity"].upper(), "Type": a["alert_type"],
                 "Source": SHORT_SOURCE.get(a["source"], "Unknown"),
                 "Data": a["data"], "Message": a["message"]} for a in alerts
            ]), hide_index=True, use_container_width=True,
                column_config={"Message": st.column_config.TextColumn(width="large")})
            st.caption("Action playbooks are grouped by alert type.")
            for alert_type in dict.fromkeys(a["alert_type"] for a in alerts):
                steps = playbook_for(alert_type)
                with st.expander(f"What to do about this {alert_type} alert"):
                    if steps:
                        for i, step in enumerate(steps, 1):
                            st.markdown(f"{i}. {step}")
                    else:
                        st.write("No playbook is available for this alert type.")
        else:
            if without_an_answer(_rows):
                st.info("No active alerts from the nodes with a good reading.")
            else:
                st.success("No active alerts — all nodes within safe parameters.")
    else:
        st.info("Waiting for readings…")

# === NODE DETAIL ==========================================================
with tabs[2]:
    if not readings_df.empty:
        node_id = st.selectbox("Select node", _choices, key="node_detail")
        row = readings_df[readings_df["node_id"] == node_id].iloc[0]
        rrow = (risks_df[risks_df["node_id"] == node_id]
                if "node_id" in risks_df.columns else pd.DataFrame())
        st.markdown(f"### {row.get('node_name', node_id)}  ·  `{node_id}`")
        st.markdown(
            "**Data source:** " + source_badge_html(row["source"])
            + "&nbsp; **Quality:** " + quality_badge_html(row["quality_flag"])
            + f"&nbsp; **Scenario:** `{row['scenario']}`",
            unsafe_allow_html=True)
        if row["source"] != "hardware":
            st.caption(f"This node's values are {source_label(row['source']).lower()} — "
                       "not a physical-sensor measurement.")
        elif row["quality_flag"] == "estimated" and node_id == leaf_node_id:
            st.caption("Physical sensor reading from the Pico 2 W leaf node: its water level "
                       "is measured (depth and rain). The leaf does not measure the other "
                       "channels, so the row is flagged `estimated` rather than `ok`.")
        elif row["quality_flag"] == "estimated":
            st.caption("Physical sensor reading. Note: air quality and water level are "
                       "non-measured placeholders on this device, so the row is flagged "
                       "`estimated` rather than `ok`.")

        _old = {"stale": " (old)", "missing": " (estimate)"}.get(row["quality_flag"], "")
        if _old:
            st.warning("**No good reading from here now.** The numbers below are "
                       + ("the last ones that came in." if _old == " (old)"
                          else "estimates, not measurements."))
        c = st.columns(4)
        c[0].metric("Temperature" + _old, f"{row['temperature']:.1f}°C")
        c[1].metric("Humidity" + _old, f"{row['humidity']:.0f}%")
        _air = daqi.clamp_index(row["air_quality"])
        c[2].metric("Air quality (UK index)" + _old, f"{_air} of 10 ({daqi.band(_air)})")
        c[3].metric("Water level" + _old, f"{row['water_level']:.2f} m")
        c = st.columns(4)
        c[0].metric("Wind speed" + _old, f"{row['wind_speed']:.1f} m/s")
        c[1].metric("Wind chill" + _old, f"{row['wind_chill']:.1f}°C")
        c[2].metric("Heat index" + _old, f"{row['heat_index']:.1f}°C")
        c[3].metric("Pressure" + _old, f"{row['barometric_pressure']:.0f} hPa")
        _advice = daqi.HEALTH_ADVICE[daqi.band(_air)]
        st.caption(f"UK Daily Air Quality Index {_air} of 10: {daqi.band(_air)}. "
                   f"Health advice: {_advice['general']} {_advice['at_risk']} "
                   f"([gov.uk]({daqi.HEALTH_ADVICE_URL}); the index here is computed "
                   "with Defra's rules from modelled or placeholder values, not an "
                   "official reading.)")

        if not rrow.empty:
            r = rrow.iloc[0]
            st.metric("Risk score" + _old, score_text(r["score"]))
            st.markdown(band_html(r["shown"], colours), unsafe_allow_html=True)
            st.markdown(f"**Why:** {shown_why({**r, 'quality_flag': row['quality_flag']})}")
            _note = _corroboration_line(r)
            if _note:
                st.markdown(_note)
            if r["level"] in ACTING_LEVELS:
                _hazard = alert_type_for(r)
                _steps = playbook_for(_hazard)
                if _steps:
                    st.markdown(f"**What to do ({_hazard})**\n\n"
                                + "\n".join(f"{i}. {step}"
                                             for i, step in enumerate(_steps, 1)))
            subs = {"Temperature": r["temp_sub"], "Humidity": r["humidity_sub"],
                    "Air quality": r["aqi_sub"], "Water level": r["water_sub"],
                    "Wind": r["wind_sub"], "Pressure": r["pressure_sub"]}
            sub_fig = px.bar(x=list(subs.keys()), y=list(subs.values()),
                             range_y=[0, 100], title=f"Risk breakdown by factor (0–100){_old}",
                             labels={"x": "Factor", "y": "Sub-score (0–100)"})
            sub_fig.update_layout(height=280, margin=dict(t=40, b=10))
            st.plotly_chart(sub_fig, use_container_width=True, theme=None)

        if len(history) > 1:
            hist = pd.DataFrame(history)
            hist["timestamp"] = (pd.to_datetime(hist["timestamp"], utc=True)
                                 .dt.tz_convert(datetime.now().astimezone().tzinfo))
            st.subheader("Recent history (last 10 min, local time)")
            if hist["quality_flag"].isin(list(UNREAD)).any():
                st.caption("Part of these lines is old or estimated data, not measured then.")
            channels = [("temperature", "°C"), ("water_level", "m"),
                        ("air_quality", "UK DAQI 1-10"), ("barometric_pressure", "hPa")]
            for i, (ch, unit) in enumerate(channels):
                if i % 2 == 0:
                    history_columns = st.columns(2)
                title = ch.replace('_', ' ').capitalize()
                line = px.line(hist, x="timestamp", y=ch, title=f"{title} ({unit})",
                               labels={"timestamp": "Local time", ch: unit})
                line.update_layout(height=200, margin=dict(t=30, b=10))
                history_columns[i % 2].plotly_chart(line, use_container_width=True, theme=None)
        else:
            st.caption("History accumulates as the engine runs.")
    else:
        st.info("Waiting for readings…")

# === AI EXPLAINABILITY ====================================================
with tabs[3]:
    st.subheader("Isolation Forest anomaly detection")
    _training_mode = run_meta.get("training_mode")
    if _training_mode == "historical":
        _train_desc = (
            "real ~30-day **Open-Meteo historical archive** (ERA5) hourly weather "
            "for one representative central-London point")
    elif _training_mode == "synthetic_fallback":
        _train_desc = (
            "a **deterministic synthetic** normal distribution (historical archive "
            "was requested but unavailable, so it fell back offline)")
    else:
        _train_desc = "a **deterministic synthetic** normal distribution (offline)"
    st.markdown(
        f"The model learns the *normal* multivariate shape of the data from {_train_desc}, "
        "then flags readings that are easy to isolate — catching unusual "
        "**combinations** of values before any single channel crosses a hard "
        "limit. Each alert says **why** it fired.")
    if not merged.empty:
        anomalous = merged[merged["ai_multiplier"] > 1.0].sort_values("anomaly_score", ascending=False)
        st.subheader("Nodes flagged as anomalous")
        if not anomalous.empty:
            for _, row in anomalous.head(12).iterrows():
                tags = ", ".join(row["top_factors"]) if isinstance(row["top_factors"], list) else ""
                mesh = {
                    "corroborated": f" · confirmed by {row.get('correlated_count', 0)}"
                                    f" of {row.get('mesh_degree', 0)} neighbours",
                    "partial": f" · partly corroborated: {row.get('correlated_count', 0)} of"
                               f" {row.get('mesh_degree', 0)} neighbours agree",
                    "uncorroborated": f" · uncorroborated: no neighbour of"
                                      f" {row.get('mesh_degree', 0)} agrees (check the sensor)",
                    "unavailable": " · cannot be corroborated (fewer than two neighbours in range)",
                }.get(row.get("corroboration"), " · isolated")
                st.markdown(
                    f"**{row['node_id']}** ({row['shown']}) — anomaly {row['anomaly_score']:.2f} · "
                    f"AI ×{row['ai_multiplier']:.2f}{mesh}  \n"
                    f"<span style='color:gray'>Contributors: {tags or 'n/a'}</span>",
                    unsafe_allow_html=True)
        else:
            _unknown = without_an_answer(_rows)
            if _unknown:
                st.info("No anomalies in the readings we have. "
                        f"No good reading or no score now: {name_list(_unknown)}.")
            else:
                st.success("No anomalies detected — all readings within learned baseline.")

        st.subheader("Anomaly score distribution")
        hist = px.histogram(merged, x="anomaly_score", nbins=20,
                            color_discrete_sequence=[ACCENT])
        hist.update_layout(height=280, margin=dict(t=10, b=10))
        st.plotly_chart(hist, use_container_width=True, theme=None)
    else:
        st.info("Waiting for risk data…")

# === EVIDENCE & VALIDATION ================================================
with tabs[4]:
    st.subheader("Evidence & validation")
    st.markdown("Reproducible evidence for judges — every row keeps its data "
                "source and quality flag, so nothing is overstated.")
    e1, e2, e3, e4 = st.columns(4)
    e1.metric("Run mode", str(run_meta.get("mode", "—")).upper())
    e2.metric("Run scenario", str(run_meta.get("scenario", "—")).upper())
    e3.metric("Judge mode", "ON" if run_meta.get("judge_mode") else "off")
    started = run_meta.get("started_at", "—")
    e4.metric("Run started", started.split("T")[0] if "T" in str(started) else str(started))

    t1, t2, t3 = st.columns(3)
    t1.metric("Total readings", stored["sensor_readings"])
    t2.metric("Total risk scores", stored["risk_scores"])
    t3.metric("Total alerts", stored["alerts"])

    st.markdown("**Export evidence (CSV + JSON):**")
    st.code("python scripts/export_evidence.py", language="bash")
    st.caption("Writes readings.csv, risk_scores.csv, alerts.csv, source_summary.csv, "
               "run_summary.json to ./evidence/")
    st.markdown("**Run a one-command validation:**")
    st.code("python scripts/run_validation.py --mode demo --scenario flood", language="bash")

# === HARDWARE READINESS ===================================================
with tabs[5]:
    st.subheader("Hardware readiness")
    status = detect()
    # Provenance is derived from ACTUAL DATA, not driver-library presence. A
    # library being importable does NOT mean a device was read, so the badge is
    # "hardware" ONLY when a reading actually carries source=="hardware". The value
    # that a silent sensor left behind does too, so its quality stands beside it.
    _sensors = [r for r in readings if r["source"] == "hardware"]
    _live = [r["node_id"] for r in _sensors if r["quality_flag"] not in UNREAD]
    _silent = [r["node_id"] for r in _sensors if r["quality_flag"] in UNREAD]
    _effective_source = effective_source_from_readings([r["source"] for r in readings])
    st.markdown("**Current node provenance:** " + source_badge_html(_effective_source)
                + "".join(quality_badge_html(q)
                          for q in sorted({r["quality_flag"] for r in _sensors})),
                unsafe_allow_html=True)
    if _live:
        st.success("A live reading with `source=\"hardware\"` is present — a physical "
                   "device has actually opened and returned data.")
    if _silent:
        st.warning(f"The sensor at {name_list([_node_name(n) for n in _silent])} was read "
                   "before, but there is no good reading from it now. The values shown there "
                   "are marked and are not live. Check the sensor and its connection.")
    if not _sensors and status["any_physical_sensor_detected"]:
        st.info("Driver library present — **no device read yet.** The Vernier driver "
                "library is importable, but no current reading has `source=\"hardware\"`, "
                "so the live data is still clearly-labelled simulation. A node only emits "
                "`source=\"hardware\"` once a device actually opens and returns a reading.")
    elif not _sensors:
        st.warning("No physical sensor detected — fallback simulation active. "
                   "The full pipeline still runs.")
    # "platform" is deliberately not shown: the full host platform string (OS
    # build, kernel, libc) is of no use to a judge and is host detail the
    # dashboard has no reason to publish. looks_like_raspberry_pi answers the
    # only question this panel actually asks.
    st.dataframe(pd.DataFrame([
        {"Check": label, "Result": result}
        for label, result in [
            ("Looks like a Raspberry Pi", "Yes" if status["looks_like_raspberry_pi"] else "No"),
            ("Vernier weather library", "Yes" if status["gdx_weather_available"] else "No"),
            ("Air-quality sensor", "Not chosen yet")]
    ]), hide_index=True, use_container_width=True)
    _leaf = leaf_panel(leaf_status)
    st.markdown("### Leaf node (Pico 2 W)")
    {"success": st.success, "info": st.info, "warning": st.warning}[_leaf["tone"]](_leaf["headline"])
    if _leaf["rows"]:
        st.dataframe(pd.DataFrame(_leaf["rows"]), hide_index=True, use_container_width=True)
    # The Vernier path is live only if a node other than the leaf's is hardware.
    _pathway_state = (
        "reading a physical device now" if set(_live) - {leaf_node_id}
        else "a device was read before, no good reading from it now"
        if set(_silent) - {leaf_node_id} else "implemented, awaiting a device")
    st.markdown(
        f"### Vernier adapter pathway ({_pathway_state})\n"
        "- `sensors/vernier_adapter.py` implements the hardware path. When a "
        "Vernier Go Direct Weather sensor is connected over USB, its node emits "
        "`source=\"hardware\"` readings while the rest of the mesh stays simulated.\n"
        "- Every adapter returns the **same canonical reading shape**, so no other "
        "module changes when sensors arrive.\n\n"
        "### Setting up a sensor\n"
        "1. On the Pi, run `./setup_pi.sh --hardware`: it installs `godirect`, "
        "Vernier's `gdx` helper and the USB permission rule (see "
        "`docs/hardware_driver_setup.md`).\n"
        "2. Connect the GDX-WTHR over USB and power it on.\n"
        "3. Run `python scripts/test_hardware_read.py` to confirm a real read, then "
        "`python run.py --mode hardware` (or `--mode auto`).\n"
        "4. The configured hardware node (`CENTRAL-LDN` by default; see "
        "`data/sensor_config.json`) switches to live hardware data; compare it "
        "against the simulated/API digital twin for the same location.")

# === PROJECT SUMMARY ======================================================
with tabs[6]:
    st.subheader("Climate Mesh — project summary")
    st.markdown(
        "**1. Real-world problem.** Official flood-zone maps say a neighbourhood is at risk, "
        "but the nearest official gauge can be kilometres away — the places most at risk "
        "are the least watched. The WMO reports that countries with limited early-warning "
        "coverage suffer nearly six times the disaster mortality of those with substantial "
        "coverage (WMO/UNDRR, *Global Status of Multi-Hazard Early Warning Systems*, 2023).\n\n"
        "**2. Technical innovation.** A decentralised mesh of 20 London nodes, an "
        "explainable Isolation Forest anomaly model, mesh correlation (nearby nodes "
        "confirming a trend escalate risk), and plain-English alerts with action playbooks.\n\n"
        "**3. Impact.** Plain-language warnings a receptionist or site manager can act on; "
        "runs offline on a single Raspberry Pi 5 with no cloud subscription.\n\n"
        "**4. What works now.** The complete pipeline — simulation, optional live "
        "Open-Meteo API data, risk scoring, alerts, dashboard, and reproducible evidence "
        "— runs today **without any physical sensors**.\n\n"
        "**5. What sensor validation adds next.** The architecture is sensor-ready: any "
        "device that outputs the standard reading format joins the mesh. Physical Vernier "
        "readings will be compared against the digital twin to validate the model.")
    st.info("Honest positioning: **sensor-ready, not sensor-dependent.** Until sensors "
            "are connected, Climate Mesh uses clearly-labelled simulated and/or API data.")

# === REAL EVENTS ==========================================================
with tabs[7]:
    from dashboard.real_events import render_real_events
    render_real_events(colours)

# --- Auto-refresh ---------------------------------------------------------
_come_back()
