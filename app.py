"""Operator dashboard for AquaNexus — resilient water network multi-agent system.

Run with:  solara run app.py

Mesa's SolaraViz provides the sidebar (scenario parameters, Play / Step / Reset) and the model
lifecycle. The main area separates network overview, performance and incident investigation.
"""
from __future__ import annotations

import solara
from mesa.visualization import SolaraViz
from mesa.visualization.utils import force_update, update_counter

from watermas import viz
from watermas.model import STRATEGIES, WaterNetworkModel
from watermas.scenarios import LEAK_SCENARIOS

DEFAULTS = {
    "strategy": "decentralised", "num_zones": 6, "num_junctions": 90, "leak_rate_per_day": 2.0,
    "leak_scenario": "random", "drought_severity": 0.2, "sensor_coverage": 0.4, "sensor_noise": 0.5,
    "sensor_failure_rate": 0.0, "message_loss": 0.0, "message_delay": 0, "num_crews": 2,
    "coordinator_failure_tick": 0, "seed": 42,
    "disruption_tick": 240, "disruption_duration": 48,
}


def _slider(label: str, value, lo, hi, step, integer: bool = False) -> dict:
    return {"type": "SliderInt" if integer else "SliderFloat", "label": label, "value": value,
            "min": lo, "max": hi, "step": step}


model_params = {
    "strategy": {"type": "Select", "label": "Strategy", "value": DEFAULTS["strategy"],
                 "values": list(STRATEGIES)},
    "num_zones": _slider("Zones", 6, 4, 8, 1, True),
    "num_junctions": _slider("Junctions", 90, 60, 120, 6, True),
    "leak_scenario": {"type": "Select", "label": "Leak scenario", "value": "random",
                      "values": list(LEAK_SCENARIOS)},
    "leak_rate_per_day": _slider("Leak rate (per day)", 2.0, 0.0, 6.0, 0.25),
    "drought_severity": _slider("Drought severity", 0.2, 0.0, 0.5, 0.05),
    "sensor_coverage": _slider("Sensor coverage", 0.4, 0.1, 1.0, 0.05),
    "sensor_noise": _slider("Sensor noise (m)", 0.5, 0.1, 2.0, 0.1),
    "sensor_failure_rate": _slider("Sensor failure rate", 0.0, 0.0, 0.5, 0.05),
    "message_loss": _slider("Message loss", 0.0, 0.0, 0.6, 0.05),
    "message_delay": _slider("Message delay (ticks)", 0, 0, 4, 1, True),
    "num_crews": _slider("Repair crews", 2, 1, 6, 1, True),
    "coordinator_failure_tick": _slider("Coordinator failure tick (0 = never)", 0, 0, 672, 24, True),
    "disruption_tick": _slider("Boundary link outage tick (0 = never)", 240, 0, 672, 24, True),
    "disruption_duration": _slider("Link outage duration (ticks)", 48, 1, 192, 1, True),
    "seed": _slider("Seed", 42, 0, 999, 1, True),
    "max_ticks": 2016,
}

show_messages = solara.reactive(False)

CSS = """
body, .v-application, .v-application--wrap, .v-main, .v-content { background: #0c1420 !important; }
.v-navigation-drawer, .v-navigation-drawer .v-card { background: #131f2e !important; color: #e2e8f0 !important; }
.v-app-bar.v-toolbar { background: #131f2e !important; border-bottom: 1px solid #304154; }
.v-toolbar__title { color: #f1f5f9 !important; font-weight: 600; }
.v-label, .v-input, .v-select__selection, .v-card__title, .v-application .v-card { color: #e2e8f0 !important; }
.v-navigation-drawer .v-card { box-shadow: none !important; border: 1px solid #304154; border-radius: 12px; }
.v-main .v-sheet, .v-main .theme--light.v-sheet, .solara-content-main { background: #0c1420 !important; }
.v-btn.primary, .v-btn.bg-primary, .bg-primary { background-color: #0e7490 !important; color: white !important; }
.wm-root { width: 100%; max-width: 1480px; margin: 0 auto; padding: 20px clamp(12px, 2vw, 30px) 36px; color: #e2e8f0; font-family: Inter, Segoe UI, system-ui, sans-serif; box-sizing: border-box; }
.wm-root h1, .wm-root h2, .wm-root h3 { color: #f1f5f9; margin: 0; }
.wm-root h2 { margin-bottom: 8px; }
.wm-hero { display: flex; align-items: center; gap: 14px; padding: 4px 0 12px; }
.wm-logo { width: 48px; height: 48px; flex: 0 0 48px; display: block; }
.wm-eyebrow { color: #67e8f9; font-size: 11px; font-weight: 700; letter-spacing: .13em; text-transform: uppercase; }
.wm-hero h1 { font-size: clamp(24px, 3vw, 34px); line-height: 1.25; margin: 6px 0; }
.wm-muted { font-size: 13px; color: #a8b8ca; line-height: 1.55; }
.wm-panel { background: linear-gradient(145deg, #162536, #111c2a); border: 1px solid #304154; border-radius: 14px; padding: 16px; min-width: 0; box-shadow: 0 8px 24px rgba(0, 0, 0, .12); }
.wm-kpis { display: grid; grid-template-columns: repeat(auto-fit, minmax(145px, 1fr)); gap: 12px; }
.wm-card { background: linear-gradient(145deg, #162536, #111c2a); border: 1px solid #304154; border-radius: 12px; padding: 14px; min-height: 104px; min-width: 0; transition: border-color .18s ease, transform .18s ease; }
.wm-card:hover { border-color: #3b7184; transform: translateY(-2px); }
.wm-card .lbl { font-size: 13px; font-weight: 600; color: #bdcada; }
.wm-card .val { font-size: clamp(23px, 2.5vw, 30px); font-weight: 700; margin-top: 6px; line-height: 1.2; font-variant-numeric: tabular-nums; white-space: nowrap; }
.wm-card .sub { font-size: 12px; color: #a8b8ca; margin-top: 6px; line-height: 1.4; }
.wm-charts { display: grid; grid-template-columns: repeat(auto-fit, minmax(min(100%, 340px), 1fr)); gap: 14px; }
.wm-charts img, .wm-panel img { width: 100% !important; height: auto !important; border-radius: 8px; }
.wm-badge { display: inline-block; padding: 5px 10px; border-radius: 6px; font-size: 12px; font-weight: 600; margin: 3px 6px 3px 0; border: 1px solid #40536a; }
.wm-status { display: flex; flex-wrap: wrap; align-items: center; gap: 10px; border: 1px solid #304154; padding: 12px 14px; border-radius: 10px; background: #131f2e; }
.wm-nav { flex-wrap: wrap !important; gap: 8px !important; padding: 8px 0; }
.wm-zones { display:grid; grid-template-columns:repeat(auto-fit,minmax(150px,1fr)); gap:10px; }
.wm-zone { border:1px solid #304154; border-radius:10px; padding:12px; background:#131f2e; }
.wm-track { height:6px; border-radius:8px; background:#304154; margin-top:8px; overflow:hidden; }
.wm-events { width:100%; border-collapse:collapse; font-size:13px; }
.wm-events th,.wm-events td { text-align:left; padding:10px; border-bottom:1px solid #304154; }
.wm-events th { color:#a8b8ca; }
.wm-nav .v-btn { border-radius: 999px !important; text-transform: none !important; letter-spacing: 0 !important; font-weight: 600; }
.wm-root :focus-visible { outline: 2px solid #67e8f9; outline-offset: 3px; }
.v-application__wrap div:has(> b > a[href="https://solara.dev"]) { display: none !important; }
@media (max-width: 700px) {
  .wm-root { padding: 14px 12px 28px; }
  .wm-hero { align-items: flex-start; gap: 11px; }
  .wm-logo { width: 42px; height: 42px; flex-basis: 42px; }
  .wm-kpis { grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 8px; }
  .wm-card { padding: 12px; min-height: 92px; }
  .wm-card .lbl { font-size: 12px; }
  .wm-card .val { font-size: 24px; }
  .wm-charts { grid-template-columns: minmax(0, 1fr); gap: 10px; }
  .wm-panel { padding: 12px; }
  .wm-status { align-items: flex-start; }
  .wm-nav { gap: 4px !important; }
}
@media (max-width: 380px) {
  .wm-kpis { grid-template-columns: minmax(0, 1fr); }
}
"""

KPI_ACCENTS = ["#ff4d5e", "#bb9af7", "#22d3ee", "#ffb020", "#7aa2f7"]


@solara.component
def KpiCards(model: WaterNetworkModel, tick: int) -> None:
    cards = "".join(
        f'<div class="wm-card"><div class="lbl">{label}</div>'
        f'<div class="val" style="color:{KPI_ACCENTS[i]}">{value}</div><div class="sub">{sub}</div></div>'
        for i, (label, value, sub) in enumerate(viz.kpis(model)))
    solara.HTML(tag="div", unsafe_innerHTML=f'<div class="wm-kpis">{cards}</div>')


def fast_forward(model: WaterNetworkModel, ticks: int) -> None:
    """Advance the model without rendering every tick (skips the 2-day learning period quickly)."""
    for _ in range(ticks):
        if not model.running:
            break
        model.step()
    force_update()


@solara.component
def Header(model: WaterNetworkModel, tick: int) -> None:
    colour = viz.STRATEGY_COLOURS[model.strategy]
    p = model.p
    badges = (f'<span class="wm-badge" style="color:{colour}">{model.strategy}</span>'
              f'<span class="wm-badge" style="color:#8b94a5">{viz.clock(max(0, model.tick - 1))}</span>'
              f'<span class="wm-badge" style="color:#8b94a5">drought {p.drought_severity:.0%} · '
              f'loss {p.message_loss:.0%} · crews {p.num_crews}</span>')
    with solara.Row(style={"align-items": "center", "justify-content": "space-between", "flex-wrap": "wrap"}):
        solara.HTML(tag="div", unsafe_innerHTML=badges)
        with solara.Row(style={"align-items": "center", "flex-wrap": "wrap"}):
            solara.Button("⏩ +6 h", on_click=lambda: fast_forward(model, 24), outlined=True, color="#22d3ee")
            solara.Button("⏩ +1 day", on_click=lambda: fast_forward(model, 96), outlined=True, color="#22d3ee")
            solara.Checkbox(label="Agent messages", value=show_messages)


@solara.component
def NetworkOverviewView(model: WaterNetworkModel, deps: list) -> None:
    show = show_messages.value
    net_fig = solara.use_memo(
        lambda: viz.network_figure(model, show, height=6.8, dpi=90),
        deps + [show],
    )
    with solara.Div(classes=["wm-panel"]):
        solara.Markdown("## Live water network")
        solara.Markdown("Explore zones, pressure, transfer links and repair crews. Enable message overlays only when investigating agent communication.")
        solara.FigureMatplotlib(net_fig, dependencies=deps + [show], format="png")
    solara.Markdown("## Zone service levels")
    zones = []
    for z, kind in enumerate(model.net.zone_types):
        demand = float(model.state.zone_demand[z])
        ratio = float(model.state.zone_delivered[z]) / demand if demand > 0 else None
        value = "—" if ratio is None or model.metrics.ticks == 0 else f"{ratio:.0%}"
        width = 0 if ratio is None or model.metrics.ticks == 0 else max(0, min(100, ratio * 100))
        tone = "#34d399" if width >= 95 else "#fbbf24" if width >= 75 else "#fb7185"
        zones.append(f'<div class="wm-zone"><strong>Zone {z+1}</strong> <span class="wm-muted">{kind}</span>'
                     f'<div style="font-size:22px;font-weight:700">{value}</div><div class="wm-track"><div style="height:100%;width:{width:.1f}%;background:{tone}"></div></div></div>')
    solara.HTML(tag="div", unsafe_innerHTML='<div class="wm-zones">'+''.join(zones)+'</div>')


@solara.component
def PerformanceView(model: WaterNetworkModel, deps: list) -> None:
    solara.Markdown("## System performance")
    solara.Markdown("Track water loss, fairness, pressure and communication overhead as the simulation progresses.")
    perf_figs = solara.use_memo(
        lambda: (
            lambda df: (
                viz.water_lost_chart(df),
                viz.gini_chart(df),
                viz.pressure_histogram(model),
                viz.messages_chart(df),
            )
        )(model.datacollector.get_model_vars_dataframe()),
        deps,
    )
    with solara.Div(classes=["wm-charts"]):
        for fig in perf_figs:
            with solara.Div(classes=["wm-panel"]):
                solara.FigureMatplotlib(fig, dependencies=deps, format="png")


@solara.component
def IncidentsView(model: WaterNetworkModel, deps: list) -> None:
    p = model.p
    leak_fig = solara.use_memo(lambda: viz.leak_timeline(model), deps)
    with solara.Div(classes=["wm-panel"]):
        solara.Markdown("## Boundary link events")
        if model.disruption_events:
            rows = ''.join(f'<tr><td>{viz.clock(tick)}</td><td>{"Link unavailable" if event == "closed" else "Link restored"}</td><td>{main}</td></tr>' for tick,event,main in reversed(model.disruption_events))
            solara.HTML(tag="div", unsafe_innerHTML='<table class="wm-events"><thead><tr><th>Simulation time</th><th>Event</th><th>Link ID</th></tr></thead><tbody>'+rows+'</tbody></table>')
        else:
            solara.Markdown("No boundary link events recorded yet. Advance the simulation to the configured outage time.")
        solara.Markdown(f"Scheduled outage: tick {p.disruption_tick if p.disruption_tick else 'disabled'} · Duration: {p.disruption_duration} ticks (15 minutes each).")
    with solara.Div(classes=["wm-panel"]):
        solara.Markdown("## Leak investigation timeline")
        solara.FigureMatplotlib(leak_fig, dependencies=deps, format="png")


@solara.component
def Dashboard(model: WaterNetworkModel) -> None:
    update_counter.get()
    view, set_view = solara.use_state("Network overview")
    deps = [id(model), model.tick]
    active = len(model.closed_mains)
    status = "Link outage active" if active else ("Link restored" if model.disruption_events else "No link outage")
    color = "#fbbf24" if active else "#86efac"
    with solara.Column(classes=["wm-root"]):
        solara.HTML(tag="div", unsafe_innerHTML=(
            '<div class="wm-hero">'
            '<svg class="wm-logo" viewBox="0 0 64 64" width="48" height="48" role="img" aria-label="AquaNexus logo">'
            '<defs>'
            '<linearGradient id="aq-bg" x1="0%" y1="0%" x2="100%" y2="100%">'
            '<stop offset="0%" stop-color="#132236"/><stop offset="100%" stop-color="#0b1523"/>'
            '</linearGradient>'
            '<linearGradient id="aq-drop" x1="20%" y1="0%" x2="80%" y2="100%">'
            '<stop offset="0%" stop-color="#67e8f9"/><stop offset="55%" stop-color="#22d3ee"/><stop offset="100%" stop-color="#0e7490"/>'
            '</linearGradient>'
            '<linearGradient id="aq-fill" x1="0%" y1="0%" x2="0%" y2="100%">'
            '<stop offset="0%" stop-color="#22d3ee" stop-opacity="0.22"/><stop offset="100%" stop-color="#0e7490" stop-opacity="0.38"/>'
            '</linearGradient>'
            '</defs>'
            '<rect x="2" y="2" width="60" height="60" rx="15" fill="url(#aq-bg)" stroke="#26425a" stroke-width="1.5"/>'
            '<path d="M32 9.5 C32 9.5 15.5 28 15.5 40.5 A16.5 16.5 0 0 0 48.5 40.5 C48.5 28 32 9.5 32 9.5 Z" '
            'fill="url(#aq-fill)" stroke="url(#aq-drop)" stroke-width="2.4" stroke-linejoin="round"/>'
            '<path d="M32 27.5 L23.5 42.5 L40.5 42.5 Z" fill="none" stroke="#67e8f9" stroke-width="1.8" stroke-linejoin="round" opacity="0.9"/>'
            '<path d="M23.5 42.5 Q32 37.5 40.5 42.5" fill="none" stroke="#34d399" stroke-width="1.6" stroke-linecap="round" opacity="0.85"/>'
            '<circle cx="32" cy="27.5" r="3.4" fill="#0c1420" stroke="#67e8f9" stroke-width="2"/>'
            '<circle cx="23.5" cy="42.5" r="3.4" fill="#0c1420" stroke="#22d3ee" stroke-width="2"/>'
            '<circle cx="40.5" cy="42.5" r="3.4" fill="#0c1420" stroke="#34d399" stroke-width="2"/>'
            '<circle cx="32" cy="27.5" r="1.3" fill="#e2e8f0"/>'
            '<circle cx="23.5" cy="42.5" r="1.3" fill="#e2e8f0"/>'
            '<circle cx="40.5" cy="42.5" r="1.3" fill="#e2e8f0"/>'
            '</svg>'
            '<div>'
            '<div class="wm-eyebrow">Resilient water distribution · Multi-agent simulation</div>'
            '<h1>AquaNexus</h1>'
            '<div class="wm-muted">Monitor supply, investigate disruptions and observe autonomous agent coordination.</div>'
            '</div></div>'))
        solara.HTML(tag="div", unsafe_innerHTML=(
            f'<div class="wm-status"><strong style="color:{color}">{status}</strong>'
            f'<span class="wm-muted">{active} unavailable boundary links · {len(model.disruption_events)} link events</span></div>'))
        Header(model, model.tick)
        KpiCards(model, model.tick)
        with solara.Row(classes=["wm-nav"]):
            for name in ("Network overview", "Performance", "Incidents"):
                solara.Button(name, on_click=lambda n=name: set_view(n), outlined=view != name,
                              color="#0e7490" if view == name else "#cbd5e1")
        if view == "Network overview":
            NetworkOverviewView(model, deps)
        elif view == "Performance":
            PerformanceView(model, deps)
        else:
            IncidentsView(model, deps)


model_state = solara.reactive(WaterNetworkModel(**DEFAULTS, max_ticks=2016))


@solara.component
def Page() -> None:
    solara.Title("AquaNexus | Resilient Water Network")
    solara.Style(CSS)
    SolaraViz(model_state, components=[], model_params=model_params, play_interval=400,
              name="AquaNexus")
    Dashboard(model_state.value)
