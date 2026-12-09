"""Matplotlib rendering of the network view and dashboard charts (dark theme).

Used by the SolaraViz dashboard (``app.py``) and the demo recorder (``watermas.record``). Only the
object-oriented Matplotlib API is used (no pyplot), so rendering is safe inside the Solara server.
"""
from __future__ import annotations

import math
from typing import TYPE_CHECKING

import numpy as np
import pandas as pd
from matplotlib.collections import LineCollection
from matplotlib.colors import LinearSegmentedColormap, to_rgba
from matplotlib.figure import Figure
from matplotlib.lines import Line2D
from matplotlib.patches import Circle, FancyBboxPatch, Polygon, Rectangle

from .messaging import PERFORMATIVES
from .network import P_HIGH, P_LOW, P_MAX
from .scenarios import TICKS_PER_DAY, TICKS_PER_HOUR

if TYPE_CHECKING:
    from .model import WaterNetworkModel

BG = "#11161d"
PANEL = "#161c25"
TEXT = "#c8cdd7"
MUTED = "#7d8696"
GRID = "#252d3a"
RED = "#ff4d5e"
GREEN = "#3ddc84"
AMBER = "#ffb020"
CYAN = "#22d3ee"
ZONE_COLOURS = ["#5b8def", "#9b7be0", "#4fb3a9", "#d98c5f", "#c97aa8", "#8fae5d", "#d4b35a", "#6fa3c7"]
PERF_COLOURS = {
    "inform": "#7aa2f7", "request": "#e0af68", "propose": "#9ece6a", "accept-proposal": "#2ac3de",
    "reject-proposal": "#f7768e", "cfp": "#bb9af7", "failure": "#ff5370", "cancel": "#737aa2",
}
STRATEGY_COLOURS = {"centralised": "#e0af68", "decentralised": "#2ac3de", "local-only": "#f7768e"}
FONT = {"family": "sans-serif"}

PRESSURE_CMAP = LinearSegmentedColormap.from_list("pressure", [
    (0.0, RED), (P_LOW / P_MAX * 0.8, RED), (P_LOW / P_MAX * 1.25, GREEN),
    (P_HIGH / P_MAX * 0.95, GREEN), (P_HIGH / P_MAX * 1.08, AMBER), (1.0, AMBER)])
FLOW_CMAP = LinearSegmentedColormap.from_list("flow", ["#2f3d52", "#3f6f8f", CYAN, "#a5f3fc"])


# --------------------------------------------------------------------------- geometry helpers
def convex_hull(points: np.ndarray) -> np.ndarray:
    """Monotone-chain convex hull (no SciPy)."""
    pts = sorted(map(tuple, points))
    if len(pts) <= 2:
        return np.array(pts)

    def cross(o, a, b):
        return (a[0] - o[0]) * (b[1] - o[1]) - (a[1] - o[1]) * (b[0] - o[0])

    lower: list = []
    for p in pts:
        while len(lower) >= 2 and cross(lower[-2], lower[-1], p) <= 0:
            lower.pop()
        lower.append(p)
    upper: list = []
    for p in reversed(pts):
        while len(upper) >= 2 and cross(upper[-2], upper[-1], p) <= 0:
            upper.pop()
        upper.append(p)
    return np.array(lower[:-1] + upper[:-1])


def _padded_hull(points: np.ndarray, pad: float) -> np.ndarray:
    hull = convex_hull(points)
    centre = hull.mean(axis=0)
    out = []
    for p in hull:
        d = p - centre
        n = np.hypot(*d) or 1.0
        out.append(p + d / n * pad)
    return np.array(out)


def _arc(p0: np.ndarray, p1: np.ndarray, bend: float = 0.25, n: int = 24) -> np.ndarray:
    mid = (p0 + p1) / 2
    d = p1 - p0
    ctrl = mid + bend * np.array([-d[1], d[0]])
    t = np.linspace(0, 1, n)[:, None]
    return (1 - t) ** 2 * p0 + 2 * (1 - t) * t * ctrl + t ** 2 * p1


def pipe_flows(model: WaterNetworkModel) -> np.ndarray:
    """Approximate flow per pipe for drawing: subtree demand along each zone's BFS tree."""
    net, s = model.net, model.state
    flows = np.zeros(len(net.pipes))
    sub = s.delivered.copy()
    order = np.argsort(-net.hops_from_inlet)
    for node in order:
        parent = net.bfs_parent[node]
        if parent >= 0:
            sub[parent] += sub[node]
    for p in net.pipes:
        if p.kind == "internal":
            if net.bfs_parent[p.v] == p.u:
                flows[p.index] = sub[p.v]
            elif net.bfs_parent[p.u] == p.v:
                flows[p.index] = sub[p.u]
            else:
                flows[p.index] = 0.25 * min(sub[p.u], sub[p.v])
        elif p.kind == "main":
            flows[p.index] = s.transfers.get(p.index, (0, 0, 0.0))[2]
        elif p.kind == "trunk":
            flows[p.index] = s.zone_inlet_used[p.zones[0]]
        else:
            flows[p.index] = abs(s.tank_flow[p.zones[0]])
    return flows


def clock(tick: int) -> str:
    day = tick // TICKS_PER_DAY
    minutes = (tick % TICKS_PER_DAY) * 15
    names = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]
    return f"Day {day + 1} ({names[day % 7]}) {minutes // 60:02d}:{minutes % 60:02d}"


# --------------------------------------------------------------------------- network view
def _style_axes(ax) -> None:
    ax.set_facecolor(BG)
    ax.set_xticks([])
    ax.set_yticks([])
    for spine in ax.spines.values():
        spine.set_visible(False)


def _agent_anchor(model: WaterNetworkModel, agent_id: int) -> np.ndarray | None:
    bus, net = model.bus, model.net
    zone = bus.zone_of(agent_id)
    role = bus.role_of(agent_id)
    if role == "coordination":
        x, y = net.pos[net.reservoir]
        return np.array([x + 0.45, y])
    if role == "maintenance":
        crew = model.crews.get(agent_id)
        return np.array(net.pos[crew.node]) if crew else None
    if zone is None:
        return None
    offset = {"distribution": (0.0, 0.08), "leak-detection": (0.0, -0.08)}.get(role, (0.0, 0.0))
    return net.zone_centre[zone] + np.array(offset)


def draw_network(model: WaterNetworkModel, ax, show_messages: bool = True) -> None:
    """Draw the full network view onto ``ax``."""
    net, s = model.net, model.state
    _style_axes(ax)
    pos = net.pos

    for z, ids in enumerate(net.zone_nodes):
        pts = np.array([pos[int(n)] for n in ids])
        hull = _padded_hull(pts, 0.09)
        colour = ZONE_COLOURS[z % len(ZONE_COLOURS)]
        ax.add_patch(Polygon(hull, closed=True, facecolor=to_rgba(colour, 0.10),
                             edgecolor=to_rgba(colour, 0.45), lw=1.2, joinstyle="round", zorder=0))
        ratio = s.zone_delivered[z] / max(s.zone_demand[z], 1e-9)
        tank = net.tank_of_zone(z)
        dx = 0.0
        y_top = hull[:, 1].max()
        if tank is not None and pos[tank.node][1] > net.zone_centre[z, 1]:
            dx = 0.1 if pos[tank.node][0] < net.zone_centre[z, 0] else -0.1
            y_top = max(y_top, pos[tank.node][1] + 0.055)
        ax.text(net.zone_centre[z, 0] + dx, y_top + 0.035,
                f"Z{z + 1} · {net.zone_types[z]} · {ratio:.0%}", color=to_rgba(colour, 0.95),
                fontsize=10, ha="center", va="bottom", fontweight="bold", zorder=6, **FONT)

    flows = pipe_flows(model)
    closed_mains = set(model.closed_mains)
    fmax = max(1.0, np.percentile(flows[flows > 0], 95) if (flows > 0).any() else 1.0)
    segs, widths, colours, styles = [], [], [], []
    for p in net.pipes:
        segs.append([pos[p.u], pos[p.v]])
        f = min(1.0, flows[p.index] / fmax)
        if p.index in closed_mains:
            widths.append(3.0)
            colours.append(to_rgba("#ff4d5e", 1.0))
            styles.append((0, (3, 3)))
        elif p.kind == "trunk":
            widths.append(0.6 + 1.6 * f)
            colours.append(to_rgba("#3a4a60", 0.55))
            styles.append((0, (3, 3)))
        else:
            widths.append(0.7 + 3.8 * f)
            colours.append(FLOW_CMAP(f))
            styles.append("solid")
    ax.add_collection(LineCollection(segs, linewidths=widths, colors=colours, linestyles=styles,
                                     capstyle="round", zorder=1))

    for m in net.mains:
        x, y = net.pipe_midpoint(m)
        open_ = m in s.transfers
        ax.scatter([x], [y], marker="D", s=46, zorder=4, linewidths=1.2,
                   facecolors=CYAN if open_ else BG, edgecolors=CYAN if open_ else "#5c6778")

    j = np.arange(net.num_junctions)
    xy = np.array([pos[int(n)] for n in j])
    size = 14 + 46 * s.demand / max(s.demand.max(), 1e-9)
    ax.scatter(xy[:, 0], xy[:, 1], s=size, c=s.pressure, cmap=PRESSURE_CMAP, vmin=0, vmax=P_MAX,
               edgecolors=BG, linewidths=0.6, zorder=3)
    failed = model.sensor_failures.failed
    sens = net.sensors
    ok = sens[~failed]
    bad = sens[failed]
    if len(ok):
        ax.scatter(xy[ok, 0], xy[ok, 1], s=size[ok] + 38, facecolors="none", edgecolors=to_rgba(TEXT, 0.55),
                   linewidths=0.7, zorder=3)
    if len(bad):
        ax.scatter(xy[bad, 0], xy[bad, 1], s=40, marker="x", c="#6b7280", linewidths=1.2, zorder=4)
    hosp = np.flatnonzero(net.hospital)
    ax.scatter(xy[hosp, 0], xy[hosp, 1] + 0.045, marker="P", s=40, c="#f4f4f5", edgecolors=RED,
               linewidths=0.6, zorder=5)

    _draw_source(ax, pos[net.reservoir], 1.0 - model.p.drought_severity, "Reservoir", "#4aa3ff", 0.075)
    for t in net.tanks:
        _draw_source(ax, pos[t.node], t.level / t.capacity, "Tank", "#38bdf8", 0.05)

    for lk in list(model.leaks.active):
        x, y = net.pipe_midpoint(lk.pipe)
        phase = 0.5 + 0.5 * math.sin(model.tick * 1.4)
        ax.add_patch(Circle((x, y), 0.03 + 0.03 * phase, fill=False, ec=to_rgba(RED, 0.95 - 0.5 * phase),
                            lw=2.2, zorder=7))
        ax.add_patch(Circle((x, y), 0.018, color=RED, zorder=7))

    leaders: list[int] = []
    for pipe, prob in sorted(list(model.suspected.items()), key=lambda kv: -kv[1]):
        x, y = net.pipe_midpoint(pipe)
        if any(net.pipe_distance(pipe, other) <= 2 for other in leaders) or len(leaders) >= 6:
            ax.scatter([x], [y], s=14, color=to_rgba(AMBER, 0.6), zorder=7, linewidths=0)
            continue
        leaders.append(pipe)
        ax.add_patch(Circle((x, y), 0.085, fill=False, ec=AMBER, lw=1.4, ls=(0, (3, 2)), zorder=7))
        ax.text(x + 0.075, y + 0.06, f"leak? {prob:.0%}", color=AMBER, fontsize=8, zorder=8,
                fontweight="bold", **FONT)

    for crew in list(model.crews.values()):
        cx, cy = pos[crew.node]
        if crew.current is not None:
            path = [crew.node] + crew.path
            if len(path) > 1:
                pts = np.array([pos[n] for n in path])
                ax.plot(pts[:, 0], pts[:, 1], color=AMBER, lw=1.2, ls=":", zorder=6)
        colour = AMBER if crew.current is not None else "#e5e7eb"
        ax.scatter([cx], [cy - 0.04], marker="^", s=120, c=colour, edgecolors=BG, linewidths=1.0, zorder=9)
        label = "repairing" if crew.repair_left else ("en route" if crew.current else "idle")
        ax.text(cx, cy - 0.11, f"crew {crew.index + 1} · {label}", color=colour, fontsize=6.5, ha="center",
                zorder=9, **FONT)

    if show_messages:
        _draw_messages(model, ax)
    if model.strategy == "centralised":
        hx, hy = _agent_anchor(model, model.directory.coordinator)
        failed_c = next(iter(model.agents_by_type.get(_coord_cls(), [])), None)
        down = bool(failed_c and failed_c.failed)
        ax.add_patch(FancyBboxPatch((hx - 0.14, hy - 0.05), 0.28, 0.1, boxstyle="round,pad=0.02",
                                    fc=to_rgba(RED if down else "#e0af68", 0.18),
                                    ec=RED if down else "#e0af68", lw=1.2, zorder=8))
        ax.text(hx, hy, "COORDINATOR DOWN" if down else "Coordinator", color=RED if down else "#e0af68",
                fontsize=9, ha="center", va="center", zorder=9, fontweight="bold", **FONT)

    xlim, ylim = view_limits(model)
    ax.set_xlim(*xlim)
    ax.set_ylim(*ylim)
    ax.set_aspect("equal")
    _legend(ax)


def view_limits(model: WaterNetworkModel) -> tuple[tuple[float, float], tuple[float, float]]:
    """Axis limits that frame the network, its labels and the legend."""
    allpos = np.array(list(model.net.pos.values()))
    return ((allpos[:, 0].min() - 0.42, allpos[:, 0].max() + 0.5),
            (allpos[:, 1].min() - 0.62, allpos[:, 1].max() + 0.22))


def _coord_cls():
    from .agents.coordination import CoordinationAgent
    return CoordinationAgent


def _draw_source(ax, xy, level: float, label: str, colour: str, half: float) -> None:
    x, y = xy
    ax.add_patch(Rectangle((x - half, y - half), 2 * half, 2 * half, fc=to_rgba(colour, 0.25), ec=colour,
                           lw=1.4, zorder=5))
    bx = x + half + 0.03
    ax.add_patch(Rectangle((bx, y - half), 0.03, 2 * half, fc=PANEL, ec=MUTED, lw=0.6, zorder=5))
    ax.add_patch(Rectangle((bx, y - half), 0.03, 2 * half * max(0.0, min(1.0, level)), fc=colour, lw=0, zorder=6))
    ax.text(x, y - half - 0.05, f"{label} {level:.0%}", color=colour, fontsize=7, ha="center", va="top",
            zorder=6, **FONT)


def _draw_messages(model: WaterNetworkModel, ax) -> None:
    seen: dict[tuple, int] = {}
    for sender, receiver, perf in list(model.bus.tick_arcs):
        a, b = _agent_anchor(model, sender), _agent_anchor(model, receiver)
        if a is None or b is None or np.allclose(a, b):
            continue
        key = (tuple(np.round(a, 3)), tuple(np.round(b, 3)), perf)
        seen[key] = seen.get(key, 0) + 1
    for i, ((a, b, perf), count) in enumerate(list(seen.items())[:80]):
        pts = _arc(np.array(a), np.array(b), bend=0.18)
        colour = PERF_COLOURS.get(perf, TEXT)
        ax.plot(pts[:, 0], pts[:, 1], color=to_rgba(colour, min(0.6, 0.22 + 0.06 * count)), lw=0.7, zorder=2)
        k = int(((model.tick * 0.37 + i * 0.17) % 1.0) * (len(pts) - 1))
        ax.scatter([pts[k, 0]], [pts[k, 1]], s=10, c=colour, zorder=8, linewidths=0)


def _legend(ax) -> None:
    items = [
        Line2D([], [], marker="o", ls="", color=RED, label="low pressure"),
        Line2D([], [], marker="o", ls="", color=GREEN, label="normal"),
        Line2D([], [], marker="o", ls="", color=AMBER, label="high"),
        Line2D([], [], marker="o", ls="", mfc="none", mec=RED, mew=2, ms=10, label="true leak"),
        Line2D([], [], marker="o", ls="", mfc="none", mec=AMBER, ms=10, label="suspected leak"),
        Line2D([], [], marker="^", ls="", color="#e5e7eb", label="repair crew"),
        Line2D([], [], marker="D", ls="", color=CYAN, label="open boundary valve"),
        Line2D([], [], marker="P", ls="", color="#f4f4f5", label="hospital"),
        Line2D([], [], color=CYAN, lw=3, label="pipe flow"),
        Line2D([], [], color=RED, lw=2, ls="--", label="unavailable link"),
    ]
    leg = ax.legend(handles=items, loc="lower left", fontsize=9, frameon=True, ncol=3, borderpad=0.6,
                    handletextpad=0.4, columnspacing=1.0)
    leg.get_frame().set_facecolor(PANEL)
    leg.get_frame().set_edgecolor(GRID)
    for t in leg.get_texts():
        t.set_color(TEXT)


def network_figure(model: WaterNetworkModel, show_messages: bool = True, height: float = 7.6,
                   dpi: int = 100) -> Figure:
    """The network view as a standalone figure (sized to the network's aspect), with the title strip."""
    (x0, x1), (y0, y1) = view_limits(model)
    width = max(8.0, height * 0.93 * (x1 - x0) / (y1 - y0))
    fig = Figure(figsize=(width, height), dpi=dpi, facecolor=BG)
    ax = fig.add_axes([0.0, 0.0, 1.0, 0.93])
    draw_network(model, ax, show_messages)
    fig.text(0.015, 0.965, f"AquaNexus · {model.strategy} · tick {model.tick}", color=TEXT, fontsize=14,
             fontweight="bold", va="center", **FONT)
    fig.text(0.985, 0.965, clock(max(0, model.tick - 1)), color=MUTED, fontsize=10, ha="right", va="center",
             **FONT)
    if show_messages:
        x = 0.015
        for perf in PERFORMATIVES:
            fig.text(x, 0.935, "● " + perf, color=PERF_COLOURS[perf], fontsize=7, va="center", **FONT)
            x += 0.028 + 0.0062 * len(perf)
    return fig


# --------------------------------------------------------------------------- charts
def _chart(title: str, size: tuple = (6.4, 3.5)) -> tuple[Figure, object]:
    fig = Figure(figsize=size, dpi=100, facecolor=PANEL)
    ax = fig.add_subplot(111)
    ax.set_facecolor(PANEL)
    ax.set_title(title, color=TEXT, fontsize=12, loc="left", fontweight="bold", **FONT)
    ax.tick_params(colors=MUTED, labelsize=10)
    for spine in ax.spines.values():
        spine.set_color(GRID)
    ax.grid(color=GRID, lw=0.6)
    fig.subplots_adjust(left=0.11, right=0.97, top=0.86, bottom=0.17)
    return fig, ax


def _hours(df: pd.DataFrame) -> np.ndarray:
    return df.index.to_numpy() / TICKS_PER_HOUR


def water_lost_chart(df: pd.DataFrame) -> Figure:
    fig, ax = _chart("Water lost to leaks (%)")
    if len(df):
        h = _hours(df)
        ax.fill_between(h, df["water_lost_tick_pct"], color=to_rgba(RED, 0.18), lw=0)
        ax.plot(h, df["water_lost_tick_pct"], color=to_rgba(RED, 0.6), lw=0.8, label="this tick")
        ax.plot(h, df["water_lost_pct"], color=RED, lw=2.0, label="cumulative")
        _small_legend(ax)
    ax.set_xlabel("hours", color=MUTED, fontsize=9)
    return fig


def gini_chart(df: pd.DataFrame) -> Figure:
    fig, ax = _chart("Supply fairness: Gini of service ratio")
    if len(df):
        h = _hours(df)
        ax.plot(h, df["gini"], color=to_rgba("#bb9af7", 0.55), lw=0.8, label="this tick")
        ax.plot(h, df["gini_mean"], color="#bb9af7", lw=2.0, label="run mean")
        ax.plot(h, 1 - df["min_zone_ratio"], color=to_rgba(AMBER, 0.7), lw=0.8, ls="--",
                label="1 − worst zone ratio")
        _small_legend(ax)
    ax.set_ylim(bottom=0)
    ax.set_xlabel("hours", color=MUTED, fontsize=9)
    return fig


def pressure_histogram(model: WaterNetworkModel) -> Figure:
    fig, ax = _chart("Junction pressure now (m)")
    p = model.state.pressure
    ax.axvspan(0, P_LOW, color=to_rgba(RED, 0.10), lw=0)
    ax.axvspan(P_HIGH, P_MAX, color=to_rgba(AMBER, 0.10), lw=0)
    bins = np.arange(0, 82, 3)
    counts, edges = np.histogram(np.clip(p, 0, 80), bins=bins)
    centres = (edges[:-1] + edges[1:]) / 2
    ax.bar(centres, counts, width=2.6, color=[PRESSURE_CMAP(c / P_MAX) for c in centres], lw=0)
    ax.set_xlim(0, 80)
    ax.text(0.98, 0.9, f"in range {np.mean((p >= P_LOW) & (p <= P_HIGH)):.0%}", transform=ax.transAxes,
            ha="right", color=TEXT, fontsize=8, **FONT)
    return fig


def messages_chart(df: pd.DataFrame, window: int = 192) -> Figure:
    fig, ax = _chart("Messages per tick by performative (log scale)")
    if len(df):
        d = df.iloc[-window:]
        h = _hours(d)
        for perf in PERFORMATIVES:
            y = d[f"msg_{perf}"].to_numpy(dtype=float)
            if y.any():
                ax.plot(h, np.maximum(y, 0.8), color=PERF_COLOURS[perf], lw=1.3, label=perf)
        ax.set_yscale("log")
        ax.set_ylim(0.8, max(10.0, float(d[[f"msg_{p}" for p in PERFORMATIVES]].to_numpy().max()) * 1.6))
        leg = ax.legend(fontsize=6, ncol=4, loc="upper left", frameon=False)
        for t in leg.get_texts():
            t.set_color(TEXT)
    ax.set_xlabel("hours", color=MUTED, fontsize=9)
    return fig


def leak_timeline(model: WaterNetworkModel, size: tuple = (10.5, 3.5)) -> Figure:
    """Gantt chart per leak: start → suspicion → confirmation → repair."""
    fig, ax = _chart("Leak timeline (true start · first suspicion · confirmation · repair)", size)
    leaks = model.leaks.leaks[-12:]
    now = model.tick / TICKS_PER_HOUR
    for i, lk in enumerate(leaks):
        start = lk.start_tick / TICKS_PER_HOUR
        end = (lk.repair_tick if lk.repair_tick is not None else model.tick) / TICKS_PER_HOUR
        conf = lk.confirm_tick / TICKS_PER_HOUR if lk.confirm_tick is not None else None
        ax.barh(i, end - start, left=start, height=0.5, color=to_rgba(RED, 0.30), ec=RED, lw=0.8)
        if conf is not None:
            ax.barh(i, end - conf, left=conf, height=0.5, color=to_rgba(CYAN, 0.25), lw=0)
        for t, marker, colour in ((lk.first_suspect_tick, "d", AMBER), (lk.confirm_tick, "o", CYAN),
                                  (lk.repair_start_tick, ">", "#e5e7eb"), (lk.repair_tick, "s", GREEN)):
            if t is not None:
                ax.scatter([t / TICKS_PER_HOUR], [i], marker=marker, c=colour, s=28, zorder=3)
        ax.text(start, i + 0.38, f"#{lk.id} {lk.rate:.1f} L/s", color=MUTED, fontsize=6.5, **FONT)
    ax.axvline(now, color=to_rgba(TEXT, 0.4), lw=0.8, ls="--")
    ax.set_yticks([])
    first = min((lk.start_tick for lk in leaks), default=0) / TICKS_PER_HOUR
    ax.set_xlim(max(0.0, first - 4), max(now, first + 12) + 1)
    ax.set_ylim(-0.7, max(len(leaks), 1) - 0.2)
    ax.set_xlabel("hours", color=MUTED, fontsize=9)
    if not leaks:
        ax.text(0.5, 0.5, "no leaks yet (leaks start after the 2-day learning period)", color=MUTED,
                transform=ax.transAxes, ha="center", fontsize=8, **FONT)
    items = [Line2D([], [], marker=m, ls="", color=c, label=lab) for m, c, lab in
             (("d", AMBER, "suspected"), ("o", CYAN, "confirmed"), (">", "#e5e7eb", "crew on site"),
              ("s", GREEN, "repaired"))]
    leg = ax.legend(handles=items, fontsize=6.5, ncol=4, loc="lower right", bbox_to_anchor=(1.0, 1.0),
                    frameon=False, borderaxespad=0.1)
    for t in leg.get_texts():
        t.set_color(TEXT)
    fig.subplots_adjust(left=0.03, right=0.99)
    return fig


def _small_legend(ax) -> None:
    leg = ax.legend(fontsize=6.5, loc="upper right", frameon=True, framealpha=0.7, facecolor=PANEL,
                    edgecolor=GRID)
    for t in leg.get_texts():
        t.set_color(TEXT)


def kpis(model: WaterNetworkModel) -> list[tuple[str, str, str]]:
    """(label, value, sub-label) for the KPI cards."""
    c = model.metrics.current
    if model.metrics.ticks == 0:
        return [(label, "—", "press ▶ or Step") for label in
                ("Water lost", "Supply fairness (Gini)", "Mean leak response", "Unmet demand", "Messages / tick")]
    return [
        ("Water lost", f"{c['water_lost_pct']:.2f}%", f"{c['leaks_active']:.0f} active leaks"),
        ("Supply fairness (Gini)", f"{c['gini_mean']:.3f}", f"worst zone {c['min_zone_ratio']:.0%} served"),
        ("Mean leak response", f"{c['mean_time_to_repair_h']:.1f} h",
         f"detect {c['mean_time_to_detect_h']:.1f} h · TP {c['true_positives']:.0f} / FP {c['false_positives']:.0f}"),
        ("Unmet demand", f"{c['unmet_pct']:.1f}%", f"critical users {c['critical_unmet_pct']:.1f}%"),
        ("Messages / tick", f"{c['messages_tick']:.0f}", f"avg {c['messages_per_tick']:.0f} · lost {c['messages_dropped']:.0f}"),
    ]
