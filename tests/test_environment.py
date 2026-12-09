"""T1-T4: network, hydraulics, leaks and demand profile."""
from __future__ import annotations

import networkx as nx
import numpy as np
import pytest

from watermas.network import P_HIGH, P_LOW, Hydraulics, generate_network
from watermas.scenarios import TICKS_PER_HOUR, daily_profile


@pytest.mark.parametrize("zones,junctions", [(4, 60), (6, 90), (8, 120), (5, 75)])
def test_t1_network_structure(zones: int, junctions: int) -> None:
    net = generate_network(np.random.default_rng(zones * junctions), junctions, zones)
    junction_nodes = [n for n, d in net.graph.nodes(data=True) if d["kind"] == "junction"]
    assert len(junction_nodes) == junctions
    assert net.num_zones == zones and len(net.zone_nodes) == zones
    assert sorted(np.unique(net.zone_of).tolist()) == list(range(zones))
    assert nx.is_connected(net.graph)
    assert nx.is_connected(net.zone_graph)
    sources = [net.reservoir] + [t.node for t in net.tanks]
    for z in range(zones):
        assert any(nx.has_path(net.graph, int(net.zone_nodes[z][0]), s) for s in sources)
    assert 1 <= len(net.tanks) <= zones / 2 + 1


def _net_and_hydraulics():
    net = generate_network(np.random.default_rng(3), 90, 6)
    return net, Hydraulics(net)


def test_t2_full_service_without_leaks() -> None:
    net, hyd = _net_and_hydraulics()
    demand = net.base_demand.copy()
    supply = 1.2 * net.zone_base_demand
    res = hyd.solve(demand, np.ones(6), supply, {}, {}, np.full(6, 0.4), update_tanks=False)
    assert np.allclose(res.delivered, demand)
    assert np.allclose(res.zone_delivered, res.zone_demand)
    assert res.total_leak == 0
    assert res.pressure.min() >= P_LOW and res.pressure.max() <= P_HIGH


def test_t3_leak_lowers_pressure_near_leak() -> None:
    net, hyd = _net_and_hydraulics()
    demand = net.base_demand.copy()
    supply = 1.5 * net.zone_base_demand
    args = (demand, np.ones(6), supply, {})
    clean = hyd.solve(*args, {}, np.full(6, 0.4), update_tanks=False)
    pipe = next(p for p in net.pipes if p.kind == "internal")
    leaky = hyd.solve(*args, {pipe.index: 4.0}, np.full(6, 0.4), update_tanks=False)
    drop = clean.pressure - leaky.pressure
    hops = net.pipe_hops[pipe.index]
    assert leaky.total_leak > 0 and leaky.zone_leak[pipe.zones[0]] > 0
    assert hops[int(np.argmax(drop))] == 0
    mean_by_hop = [drop[hops == h].mean() for h in range(4) if (hops == h).any()]
    assert all(a >= b for a, b in zip(mean_by_hop, mean_by_hop[1:]))


def test_t4_demand_profile_two_peaks_and_night_minimum() -> None:
    for weekend in (False, True):
        prof = daily_profile("residential", weekend)
        n = len(prof)
        peaks = [i for i in range(n) if prof[i] > prof[i - 1] and prof[i] >= prof[(i + 1) % n]
                 and prof[i] > 1.2]
        assert len(peaks) == 2
        hours = [p / TICKS_PER_HOUR for p in peaks]
        assert 5 <= hours[0] <= 10 and 17 <= hours[1] <= 22
        assert 0 <= int(np.argmin(prof)) / TICKS_PER_HOUR <= 5
