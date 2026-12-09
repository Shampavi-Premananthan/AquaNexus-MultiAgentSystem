"""Network generation, zones and simplified hydraulics (MODEL_SPEC.md §4).

Flows are in L/s. Tank volumes are in "L/s·ticks" (the volume a flow of 1 L/s delivers in one tick).
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field

import networkx as nx
import numpy as np

from .scenarios import ZONE_TYPES

P_NOMINAL = 50.0        # inlet head above the inlet junction (m)
P_LOW = 15.0
P_HIGH = 60.0
P_MAX = 100.0
HEADLOSS = 10.0         # head loss to the farthest junction at nominal demand (m)
HOP_GAMMA = 0.25        # how strongly far junctions lose service under shortage
LEAK_DROP_PER_FLOW = 2.5  # m of pressure drop per L/s of leak flow, at the pipe ends
LEAK_DROP_MAX = 30.0
LEAK_DECAY = 0.5        # leak drop multiplier per hop
LEAK_REF_PRESSURE = 40.0
FAR = 99


@dataclass
class Pipe:
    """A pipe. ``kind`` is internal, main (inter-zone with a boundary valve), trunk or tank."""

    index: int
    u: int
    v: int
    kind: str
    zones: tuple[int, ...]
    capacity: float
    length: float


@dataclass
class Tank:
    """A storage tank attached to one zone."""

    node: int
    zone: int
    attach: int
    capacity: float
    level: float
    max_rate: float


@dataclass
class WaterNetwork:
    """The generated pipe network and its static attributes."""

    graph: nx.Graph
    pos: dict[int, tuple[float, float]]
    num_junctions: int
    num_zones: int
    zone_of: np.ndarray
    zone_nodes: list[np.ndarray]
    zone_types: list[str]
    inlets: list[int]
    reservoir: int
    tanks: list[Tank]
    pipes: list[Pipe]
    zone_graph: nx.Graph
    elevation: np.ndarray
    rel_elevation: np.ndarray
    base_demand: np.ndarray
    has_sensor: np.ndarray
    hospital: np.ndarray
    hops_from_inlet: np.ndarray
    hop_dist: np.ndarray
    bfs_parent: np.ndarray
    zone_centre: np.ndarray
    pipe_hops: np.ndarray = field(init=False)

    def __post_init__(self) -> None:
        hops = np.full((len(self.pipes), self.num_junctions), FAR, dtype=np.int16)
        for p in self.pipes:
            if p.kind in ("internal", "main"):
                hops[p.index] = np.minimum(self.hop_dist[:, p.u], self.hop_dist[:, p.v])
        self.pipe_hops = hops

    @property
    def leak_pipes(self) -> list[int]:
        return [p.index for p in self.pipes if p.kind in ("internal", "main")]

    @property
    def mains(self) -> list[int]:
        return [p.index for p in self.pipes if p.kind == "main"]

    @property
    def sensors(self) -> np.ndarray:
        return np.flatnonzero(self.has_sensor)

    @property
    def zone_base_demand(self) -> np.ndarray:
        return np.bincount(self.zone_of, weights=self.base_demand, minlength=self.num_zones)

    def zone_pipes(self, zone: int) -> list[int]:
        """Internal pipes of ``zone`` plus the mains that touch it."""
        return [p.index for p in self.pipes if p.kind in ("internal", "main") and zone in p.zones]

    def neighbours(self, zone: int) -> list[int]:
        return sorted(self.zone_graph.neighbors(zone))

    def main_between(self, a: int, b: int) -> int:
        return int(self.zone_graph.edges[a, b]["main"])

    def tank_of_zone(self, zone: int) -> Tank | None:
        for t in self.tanks:
            if t.zone == zone:
                return t
        return None

    def pipe_distance(self, a: int, b: int) -> int:
        """Hop distance between two pipes (between their nearest endpoints)."""
        pa, pb = self.pipes[a], self.pipes[b]
        return int(min(self.hop_dist[pa.u, pb.u], self.hop_dist[pa.u, pb.v],
                       self.hop_dist[pa.v, pb.u], self.hop_dist[pa.v, pb.v]))

    def pipe_midpoint(self, idx: int) -> tuple[float, float]:
        p = self.pipes[idx]
        (x1, y1), (x2, y2) = self.pos[p.u], self.pos[p.v]
        return (x1 + x2) / 2, (y1 + y2) / 2


def _grid_shape(num_zones: int) -> tuple[int, int]:
    cols = max(2, math.ceil(num_zones / 2))
    return cols, math.ceil(num_zones / cols)


def _zone_points(rng: np.random.Generator, n: int, centre: np.ndarray, radius: float) -> np.ndarray:
    pts: list[np.ndarray] = []
    min_sep = radius * 0.22
    tries = 0
    while len(pts) < n:
        r = radius * math.sqrt(rng.random())
        a = rng.uniform(0, 2 * math.pi)
        p = centre + r * np.array([math.cos(a), math.sin(a)])
        tries += 1
        if tries > 2000 or all(np.hypot(*(p - q)) > min_sep for q in pts):
            pts.append(p)
    return np.array(pts)


def _zone_edges(rng: np.random.Generator, pts: np.ndarray) -> list[tuple[int, int]]:
    """Minimum spanning tree plus a few short loop-closing edges."""
    n = len(pts)
    dist = np.hypot(*(pts[:, None, :] - pts[None, :, :]).transpose(2, 0, 1))
    complete = nx.Graph()
    for i in range(n):
        for j in range(i + 1, n):
            complete.add_edge(i, j, weight=dist[i, j])
    tree = nx.minimum_spanning_tree(complete)
    edges = set(tuple(sorted(e)) for e in tree.edges())
    degree = dict(tree.degree())
    for i in range(n):
        for j in np.argsort(dist[i])[1:4]:
            e = tuple(sorted((i, int(j))))
            if e in edges or degree[i] >= 4 or degree[int(j)] >= 4:
                continue
            if dist[i, j] < 0.24 and rng.random() < 0.35:
                edges.add(e)
                degree[e[0]] += 1
                degree[e[1]] += 1
    return sorted(edges)


def generate_network(rng: np.random.Generator, num_junctions: int = 90, num_zones: int = 6,
                     sensor_coverage: float = 0.4, hospital_rate: float = 0.03,
                     supply_factor: float = 1.4) -> WaterNetwork:
    """Generate a zoned network: random geometric clusters joined by inter-zone mains.

    One reservoir feeds every zone inlet through a trunk main; one tank per 2-3 zones.
    """
    if not 4 <= num_zones <= 8:
        raise ValueError("num_zones must be 4-8")
    if num_junctions < 6 * num_zones:
        raise ValueError("need at least 6 junctions per zone")
    cols, rows = _grid_shape(num_zones)
    counts = np.full(num_zones, num_junctions // num_zones)
    counts[rng.choice(num_zones, num_junctions % num_zones, replace=False)] += 1

    g = nx.Graph()
    pos: dict[int, tuple[float, float]] = {}
    zone_of = np.zeros(num_junctions, dtype=int)
    zone_nodes: list[np.ndarray] = []
    centres = np.zeros((num_zones, 2))
    grid_of: dict[tuple[int, int], int] = {}
    edges_internal: list[tuple[int, int, int]] = []
    start = 0
    for z in range(num_zones):
        c, r = z % cols, z // cols
        grid_of[(c, r)] = z
        centre = np.array([c * 1.0, (rows - 1 - r) * 1.0]) + rng.uniform(-0.06, 0.06, 2)
        centres[z] = centre
        pts = _zone_points(rng, int(counts[z]), centre, 0.38)
        ids = np.arange(start, start + counts[z])
        for k, node in enumerate(ids):
            pos[int(node)] = (float(pts[k, 0]), float(pts[k, 1]))
            g.add_node(int(node), kind="junction", zone=z)
        zone_of[ids] = z
        zone_nodes.append(ids)
        for i, j in _zone_edges(rng, pts):
            edges_internal.append((int(ids[i]), int(ids[j]), z))
        start += counts[z]

    for u, v, z in edges_internal:
        g.add_edge(u, v)

    inlets = []
    for z in range(num_zones):
        ids = zone_nodes[z]
        d = [np.hypot(pos[int(n)][0] - centres[z, 0], pos[int(n)][1] - centres[z, 1]) for n in ids]
        inlets.append(int(ids[int(np.argmin(d))]))

    zone_graph = nx.Graph()
    zone_graph.add_nodes_from(range(num_zones))
    mains: list[tuple[int, int, int, int]] = []
    for (c, r), z in grid_of.items():
        for dc, dr in ((1, 0), (0, 1)):
            other = grid_of.get((c + dc, r + dr))
            if other is None:
                continue
            a, b = zone_nodes[z], zone_nodes[other]
            pa = np.array([pos[int(n)] for n in a])
            pb = np.array([pos[int(n)] for n in b])
            dist = np.hypot(*(pa[:, None, :] - pb[None, :, :]).transpose(2, 0, 1))
            i, j = np.unravel_index(np.argmin(dist), dist.shape)
            mains.append((int(a[i]), int(b[j]), z, other))
    base_demand = rng.uniform(0.6, 2.4, num_junctions)
    zone_base = np.bincount(zone_of, weights=base_demand, minlength=num_zones)

    pipes: list[Pipe] = []

    def add_pipe(u: int, v: int, kind: str, zones: tuple[int, ...], capacity: float) -> int:
        (x1, y1), (x2, y2) = pos[u], pos[v]
        idx = len(pipes)
        pipes.append(Pipe(idx, u, v, kind, zones, capacity, 1000.0 * math.hypot(x2 - x1, y2 - y1)))
        g.add_edge(u, v, pipe=idx, kind=kind)
        return idx

    for u, v, z in edges_internal:
        add_pipe(u, v, "internal", (z,), float(zone_base[z]))
    main_cap = 0.35 * float(zone_base.mean())
    for u, v, za, zb in mains:
        idx = add_pipe(u, v, "main", (za, zb), main_cap)
        zone_graph.add_edge(za, zb, main=idx)
    if not nx.is_connected(zone_graph):
        raise RuntimeError("zone grid is not connected")

    reservoir = num_junctions
    xs = centres[:, 0]
    pos[reservoir] = (float(xs.mean()), float(centres[:, 1].max() + 0.7))
    g.add_node(reservoir, kind="reservoir")
    for z in range(num_zones):
        add_pipe(reservoir, inlets[z], "trunk", (z,), 1.5 * supply_factor * float(zone_base[z]))

    hops_from_inlet = np.zeros(num_junctions, dtype=int)
    bfs_parent = np.full(num_junctions, -1)
    for z in range(num_zones):
        sub = g.subgraph(int(n) for n in zone_nodes[z])
        for node, h in nx.single_source_shortest_path_length(sub, inlets[z]).items():
            hops_from_inlet[node] = h
        for parent, child in nx.bfs_edges(sub, inlets[z]):
            bfs_parent[child] = parent

    junction_graph = g.subgraph(range(num_junctions))
    hop_dist = np.full((num_junctions, num_junctions), FAR, dtype=np.int16)
    for src, lengths in nx.all_pairs_shortest_path_length(junction_graph):
        for dst, h in lengths.items():
            hop_dist[src, dst] = h

    n_tanks = max(1, round(num_zones / 2.5))
    tanks: list[Tank] = []
    tank_zones = sorted(set(int(round(x)) for x in np.linspace(0, num_zones - 1, n_tanks)))
    for k, z in enumerate(tank_zones):
        ids = zone_nodes[z]
        attach = int(ids[int(np.argmax(hops_from_inlet[ids]))])
        node = reservoir + 1 + k
        ax, ay = pos[attach]
        dx, dy = ax - centres[z, 0], ay - centres[z, 1]
        norm = math.hypot(dx, dy) or 1.0
        pos[node] = (ax + 0.14 * dx / norm, ay + 0.14 * dy / norm)
        g.add_node(node, kind="tank", zone=z)
        group = float(zone_base.mean()) * 2.5
        tanks.append(Tank(node, z, attach, capacity=16.0 * group, level=0.6 * 16.0 * group,
                          max_rate=0.35 * group))
        add_pipe(node, attach, "tank", (z,), 0.35 * group)

    rel_elev = np.clip(rng.normal(1.5, 4.5, num_junctions), -9.0, 12.0)
    rel_elev[inlets] = 0.0
    zone_elev = rng.uniform(20.0, 50.0, num_zones)
    elevation = zone_elev[zone_of] + rel_elev

    has_sensor = rng.random(num_junctions) < sensor_coverage
    for z in range(num_zones):
        ids = zone_nodes[z]
        missing = 2 - int(has_sensor[ids].sum())
        if missing > 0:
            has_sensor[rng.choice(ids[~has_sensor[ids]], missing, replace=False)] = True
    hospital = rng.random(num_junctions) < hospital_rate
    if not hospital.any():
        hospital[int(rng.integers(num_junctions))] = True

    types = list(rng.choice(ZONE_TYPES, num_zones, p=[0.5, 0.25, 0.25]))
    types[0] = "residential"
    if num_zones >= 3 and "commercial" not in types:
        types[int(rng.integers(1, num_zones))] = "commercial"

    for n in range(num_junctions):
        g.nodes[n].update(elevation=float(elevation[n]), base_demand=float(base_demand[n]),
                          has_sensor=bool(has_sensor[n]), hospital=bool(hospital[n]))

    return WaterNetwork(graph=g, pos=pos, num_junctions=num_junctions, num_zones=num_zones,
                        zone_of=zone_of, zone_nodes=zone_nodes, zone_types=[str(t) for t in types],
                        inlets=inlets, reservoir=reservoir, tanks=tanks, pipes=pipes,
                        zone_graph=zone_graph, elevation=elevation, rel_elevation=rel_elev,
                        base_demand=base_demand, has_sensor=has_sensor, hospital=hospital,
                        hops_from_inlet=hops_from_inlet, hop_dist=hop_dist, bfs_parent=bfs_parent,
                        zone_centre=centres)


@dataclass
class HydraulicResult:
    """Outcome of one hydraulic tick."""

    demand: np.ndarray
    delivered: np.ndarray
    ratio: np.ndarray
    pressure: np.ndarray
    head: np.ndarray
    zone_demand: np.ndarray
    zone_delivered: np.ndarray
    zone_leak: np.ndarray
    zone_inflow: np.ndarray
    zone_inlet_used: np.ndarray
    tank_flow: np.ndarray
    leak_flow: dict[int, float]
    transfers: dict[int, tuple[int, int, float]]

    @property
    def total_leak(self) -> float:
        return float(self.zone_leak.sum())

    @property
    def total_supplied(self) -> float:
        return float(self.zone_delivered.sum() + self.zone_leak.sum())


class Hydraulics:
    """Zone-level mass balance plus a junction pressure formula (MODEL_SPEC.md §4)."""

    def __init__(self, net: WaterNetwork) -> None:
        self.net = net
        self.hmax = np.array([max(1, net.hops_from_inlet[ids].max()) for ids in net.zone_nodes])
        self.weights = 1.0 / (1.0 + HOP_GAMMA * net.hops_from_inlet)
        self.zone_tank = [net.tank_of_zone(z) for z in range(net.num_zones)]

    def head(self, setting: np.ndarray, demand_mult: np.ndarray) -> np.ndarray:
        """Pressure each junction would have with full service and no leaks."""
        z = self.net.zone_of
        loss = HEADLOSS * demand_mult[z] ** 2 * self.net.hops_from_inlet / self.hmax[z]
        return setting[z] * (P_NOMINAL - self.net.rel_elevation - loss)

    def leak_flows(self, leaks: dict[int, float], head: np.ndarray) -> dict[int, float]:
        """Pressure-dependent leak outflow: rate × sqrt(local head / 40 m)."""
        out = {}
        for pipe, rate in leaks.items():
            p = self.net.pipes[pipe]
            h = 0.5 * (head[p.u] + head[p.v])
            out[pipe] = rate * math.sqrt(min(2.0, max(0.25, h / LEAK_REF_PRESSURE)))
        return out

    def _distribute(self, demand: np.ndarray, ids: np.ndarray, available: float) -> np.ndarray:
        d = demand[ids]
        total = d.sum()
        if available >= total - 1e-12:
            return np.ones(len(ids))
        if available <= 0:
            return np.zeros(len(ids))
        w = self.weights[ids]
        lo, hi = 0.0, 1.0 / w.min()
        for _ in range(40):
            lam = 0.5 * (lo + hi)
            if (d * np.minimum(1.0, lam * w)).sum() > available:
                hi = lam
            else:
                lo = lam
        return np.minimum(1.0, lo * w)

    def solve(self, demand: np.ndarray, setting: np.ndarray, inlet_alloc: np.ndarray,
              transfers: dict[int, tuple[int, int, float]], leaks: dict[int, float],
              tank_reserve: np.ndarray, update_tanks: bool = True) -> HydraulicResult:
        """Run one tick. ``transfers`` maps main pipe → (from_zone, to_zone, L/s)."""
        net = self.net
        nz = net.num_zones
        zdem = np.bincount(net.zone_of, weights=demand, minlength=nz)
        mult = zdem / np.maximum(net.zone_base_demand, 1e-9)
        head = self.head(setting, mult)

        max_drain = np.zeros(nz)
        for z, t in enumerate(self.zone_tank):
            if t is not None:
                max_drain[z] = min(t.max_rate, max(0.0, t.level - tank_reserve[z] * t.capacity))
        out_total = np.zeros(nz)
        for _, (a, _b, amt) in transfers.items():
            out_total[a] += amt
        scale = np.ones(nz)
        cap = inlet_alloc + max_drain
        mask = out_total > cap
        scale[mask] = cap[mask] / out_total[mask]
        applied: dict[int, tuple[int, int, float]] = {}
        inflow = inlet_alloc.astype(float).copy()
        for pipe, (a, b, amt) in transfers.items():
            amt = min(amt * scale[a], net.pipes[pipe].capacity)
            if amt <= 1e-9:
                continue
            applied[pipe] = (a, b, amt)
            inflow[a] -= amt
            inflow[b] += amt

        leak_flow = self.leak_flows(leaks, head)
        zleak_want = np.zeros(nz)
        for pipe, f in leak_flow.items():
            zs = net.pipes[pipe].zones
            for z in zs:
                zleak_want[z] += f / len(zs)

        delivered = np.zeros_like(demand)
        ratio = np.ones_like(demand)
        zdel = np.zeros(nz)
        zleak = np.zeros(nz)
        tank_flow = np.zeros(nz)
        inlet_used = inlet_alloc.astype(float).copy()
        for z in range(nz):
            ids = net.zone_nodes[z]
            avail_max = max(0.0, inflow[z] + max_drain[z])
            zleak[z] = min(zleak_want[z], avail_max)
            zdel[z] = min(zdem[z], avail_max - zleak[z])
            r = self._distribute(demand, ids, zdel[z])
            ratio[ids] = r
            delivered[ids] = demand[ids] * r
            need = zdel[z] + zleak[z] - inflow[z]
            t = self.zone_tank[z]
            if need > 0:
                tank_flow[z] = min(need, max_drain[z])
            elif t is not None:
                fill = min(-need, t.max_rate, t.capacity - t.level)
                tank_flow[z] = -fill
                inlet_used[z] = max(0.0, inlet_alloc[z] - (-need - fill))
            else:
                inlet_used[z] = max(0.0, inlet_alloc[z] + need)
            if update_tanks and t is not None:
                t.level = float(np.clip(t.level - tank_flow[z], 0.0, t.capacity))

        leak_actual = {}
        for pipe, f in leak_flow.items():
            zs = net.pipes[pipe].zones
            frac = np.mean([zleak[z] / zleak_want[z] if zleak_want[z] > 0 else 0.0 for z in zs])
            leak_actual[pipe] = f * float(frac)

        drop = np.zeros_like(demand)
        for pipe, f in leak_actual.items():
            mag = min(LEAK_DROP_MAX, LEAK_DROP_PER_FLOW * f)
            hops = net.pipe_hops[pipe].astype(float)
            drop += np.where(hops <= 5, mag * LEAK_DECAY ** hops, 0.0)
        pressure = np.clip(ratio * head - drop, 0.0, P_MAX)
        return HydraulicResult(demand=demand, delivered=delivered, ratio=ratio, pressure=pressure,
                               head=head, zone_demand=zdem, zone_delivered=zdel, zone_leak=zleak,
                               zone_inflow=inflow, zone_inlet_used=inlet_used, tank_flow=tank_flow,
                               leak_flow=leak_actual, transfers=applied)
