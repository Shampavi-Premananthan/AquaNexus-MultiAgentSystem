"""Regression tests for temporary transfer-link closure and recovery."""
import pytest
from watermas.model import WaterNetworkModel
from watermas.agents.distribution import DistributionAgent

@pytest.mark.parametrize('strategy', ['centralised', 'decentralised', 'local-only'])
def test_link_closure_and_reopening(strategy):
    m = WaterNetworkModel(strategy=strategy, seed=7, leak_rate_per_day=0,
                          disruption_tick=2, disruption_duration=3)
    main = m.disruption_main
    a, b = m.net.pipes[main].zones
    assert b in m.available_neighbours(a)
    for _ in range(2):
        m.step()
    da = next(x for x in m.agents_by_type[DistributionAgent] if x.zone == a)
    da.next_transfers[main] = (a, b, 1.0)
    m.step()
    assert main in m.closed_mains
    assert main not in m.state.transfers
    assert b not in da.neighbours
    for _ in range(2):
        m.step()
        assert main not in m.state.transfers
    m.step()
    assert main not in m.closed_mains
    assert b in da.neighbours
    assert m.disruption_events == [(2, 'closed', main), (5, 'reopened', main)]

def test_disabled_disruption():
    m = WaterNetworkModel(seed=7, disruption_tick=0)
    m.step()
    assert not m.closed_mains and not m.disruption_events
