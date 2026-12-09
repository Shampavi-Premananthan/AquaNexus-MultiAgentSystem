"""T9-T13: consensus, negotiated allocation, Contract Net and strategy-level behaviour."""
from __future__ import annotations

import networkx as nx
import numpy as np
import pytest

from watermas.agents.distribution import DistributionAgent
from watermas.agents.leak_detection import LeakDetectionAgent
from watermas.agents.maintenance import MaintenanceAgent
from watermas.model import WaterNetworkModel
from watermas.protocols.allocation import (Offer, WaterRequest, fair_split, proportional_fair_allocation,
                                           select_offers)
from watermas.protocols.consensus import ConsensusState, consensus_update
from watermas.protocols.contract_net import select_winner

from .conftest import run, sensored_pipe


# ---------------------------------------------------------------- T9 consensus
def test_t9_pair_consensus_converges() -> None:
    x, y = 0.9, 0.1
    for _ in range(20):
        x, y = consensus_update(x, {"b": y}, 0.3), consensus_update(y, {"a": x}, 0.3)
    assert abs(x - 0.5) < 0.01 and abs(y - 0.5) < 0.01


@pytest.mark.parametrize("graph", [nx.cycle_graph(6), nx.grid_2d_graph(2, 4), nx.path_graph(5)])
def test_t9_graph_consensus_converges_to_average(graph) -> None:
    nodes = list(graph.nodes)
    rng = np.random.default_rng(0)
    states = {n: ConsensusState(eps=0.3) for n in nodes}
    for n in nodes:
        states[n].set_local("k", float(rng.random()))
    target = np.mean([s.values["k"] for s in states.values()])
    for _ in range(200):
        msgs = {n: states[n].values["k"] for n in nodes}
        for n in nodes:
            for j in graph.neighbors(n):
                states[n].receive(j, {"k": msgs[j]}, graph.degree(j))
        for n in nodes:
            states[n].round({"k": list(graph.neighbors(n))}, graph.degree(n), metropolis={"k"})
    assert all(abs(s.values["k"] - target) < 0.01 for s in states.values())


def test_t9_lost_messages_use_stale_values() -> None:
    s = ConsensusState(eps=0.3)
    s.set_local("k", 1.0)
    s.receive("j", {"k": 0.0}, 1)
    s.round({"k": ["j"]}, 1)
    s.round({"k": ["j"]}, 1)
    assert s.values["k"] == pytest.approx(0.49)


# ---------------------------------------------------------------- T10 allocation
def test_t10_fairness_rule_splits_proportionally() -> None:
    reqs = [WaterRequest(1, 4.0, 1.0), WaterRequest(2, 4.0, 2.0), WaterRequest(3, 2.0, 1.0)]
    split = fair_split(6.0, reqs, {1: 100, 2: 100, 3: 100})
    assert sum(split.values()) == pytest.approx(6.0)
    weights = {1: 4.0, 2: 8.0, 3: 2.0}
    for z in split:
        assert split[z] == pytest.approx(6.0 * weights[z] / 14.0)
    assert all(v > 0 for v in split.values())
    assert fair_split(20.0, reqs, {1: 100, 2: 100, 3: 100}) == {1: 4.0, 2: 4.0, 3: 2.0}


def test_t10_fairness_respects_caps_and_redistributes() -> None:
    reqs = [WaterRequest(1, 10.0, 1.0), WaterRequest(2, 10.0, 1.0)]
    split = fair_split(8.0, reqs, {1: 1.0, 2: 100.0})
    assert split[1] == pytest.approx(1.0) and split[2] == pytest.approx(7.0)


def test_t10_requester_accepts_cheapest_offers_first() -> None:
    accepted, rejected = select_offers(5.0, [Offer(1, 4.0, 2.0), Offer(2, 3.0, 1.0), Offer(3, 3.0, 3.0)])
    assert accepted == {2: 3.0, 1: 2.0} and rejected == [3]


def test_t10_central_proportional_fairness() -> None:
    alloc = proportional_fair_allocation(9.0, {0: 6.0, 1: 6.0}, {0: 1.0, 1: 2.0}, {0: 10, 1: 10})
    assert sum(alloc.values()) == pytest.approx(9.0)
    assert alloc[1] / 6.0 == pytest.approx(2 * alloc[0] / 6.0)


def test_t10_deficit_zone_receives_water_from_neighbour(quiet_params) -> None:
    model = WaterNetworkModel(strategy="decentralised", **quiet_params)
    share = model.static_share
    poor = 0
    moved = share[poor] * 0.6
    share[poor] -= moved
    for nb in model.net.neighbours(poor):
        share[nb] += moved / len(model.net.neighbours(poor))
    received = 0.0
    for _ in range(60):
        model.step()
        received += sum(a for (_, b, a) in model.state.transfers.values() if b == poor)
    assert received > 0
    accepted = [r for r in model.bus.log_rows() if r["performative"] == "accept-proposal"
                and r["sender_role"] == "distribution" and r["sender_zone"] == poor]
    assert accepted


# ---------------------------------------------------------------- T11 Contract Net
def test_t11_lowest_bid_wins() -> None:
    assert select_winner({10: 7.5, 11: 3.0, 12: 3.0}) == 11
    assert select_winner({}) is None


def _quiet_decentralised(**kw) -> WaterNetworkModel:
    return WaterNetworkModel(strategy="decentralised", leak_rate_per_day=0.0, seed=7, num_crews=3, **kw)


def test_t11_contract_net_awards_lowest_eta(quiet_params) -> None:
    model = _quiet_decentralised()
    run(model, 3)
    lda = next(a for a in model.agents_by_type[LeakDetectionAgent] if a.zone == 0)
    pipe = sensored_pipe(model)
    lda._announce(lda._new_task(pipe, 0.9))
    crews = {c.unique_id: c for c in model.agents_by_type[MaintenanceAgent]}
    etas = {cid: c.estimate_completion(pipe) for cid, c in crews.items()}
    run(model, 3)
    winner = next(cid for cid, c in crews.items() if c.current or c.queue or c.false_alarms)
    assert etas[winner] == min(etas.values())
    rejects = [r for r in model.bus.log_rows() if r["performative"] == "reject-proposal"
               and r["topic"] == "repair"]
    assert len(rejects) == len(crews) - 1


def test_t11_false_alarm_produces_failure_and_lowers_confidence() -> None:
    model = _quiet_decentralised()
    run(model, 3)
    lda = next(a for a in model.agents_by_type[LeakDetectionAgent] if a.zone == 0)
    lda._announce(lda._new_task(sensored_pipe(model), 0.9))
    run(model, 40)
    failures = [r for r in model.bus.log_rows() if r["performative"] == "failure"]
    assert failures and failures[0]["receiver"] == lda.unique_id
    assert lda.false_alarms == 1 and lda.belief.weight < 1.0


# ---------------------------------------------------------------- T12-T13 strategies
def test_t12_decentralised_detects_and_repairs_injected_leak(quiet_params) -> None:
    model = WaterNetworkModel(strategy="decentralised", **quiet_params)
    run(model, 200)
    leak = model.leaks.inject(sensored_pipe(model), 4.0, model.tick)
    while model.running:
        model.step()
    assert leak.confirm_tick is not None
    assert leak.repair_tick is not None


def test_t13_local_only_sends_no_inter_zone_messages() -> None:
    model = WaterNetworkModel(strategy="local-only", seed=3, drought_severity=0.3, leak_rate_per_day=2.0)
    run(model, 300)
    assert model.bus.total_sent > 0
    assert model.bus.inter_zone_sent == 0
    for r in model.bus.log_rows():
        if r["sender_zone"] is not None and r["receiver_zone"] is not None:
            assert r["sender_zone"] == r["receiver_zone"]
    das = model.agents_by_type[DistributionAgent]
    assert all(not da.intention["transfers"] for da in das)
