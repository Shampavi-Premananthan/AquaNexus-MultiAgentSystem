"""T7-T8: sensors, leak detection and the centralised baseline."""
from __future__ import annotations

from watermas.agents.coordination import CoordinationAgent
from watermas.agents.distribution import DistributionAgent
from watermas.agents.leak_detection import LeakDetectionAgent
from watermas.agents.sensor import SensorAgent
from watermas.model import WaterNetworkModel

from .conftest import run, sensored_pipe


def test_t7_failed_sensors_are_silent_and_ignored(quiet_params) -> None:
    model = WaterNetworkModel(strategy="decentralised", **quiet_params)
    run(model, 5)
    sensors = list(model.agents_by_type[SensorAgent])
    failed = sensors[:5]
    for s in failed:
        model.sensor_failures.failed[s.index] = True
    model.sensor_failures.mean_duration = 1e9
    model.sensor_failures._p_recover = 0.0
    model.sensor_failures._p_fail = 0.0
    start = model.bus.total_sent
    model.step()
    rows = [r for r in model.bus.log_rows() if r["sent_at"] == model.tick - 1 and r["topic"] == "reading"]
    senders = {r["sender"] for r in rows}
    assert all(s.unique_id not in senders for s in failed)
    assert len(rows) == len(sensors) - len(failed)
    assert model.bus.total_sent > start
    failed_nodes = {s.node for s in failed}
    for lda in model.agents_by_type[LeakDetectionAgent]:
        assert not failed_nodes & set(lda.readings)
        expected = {s.node for s in sensors if s.zone == lda.zone and s not in failed}
        assert set(lda.readings) == expected
        assert lda.belief.last_used == len(expected)


def test_t8_coordinator_detects_large_leak_within_20_ticks(quiet_params) -> None:
    model = WaterNetworkModel(strategy="centralised", **quiet_params)
    run(model, 200)
    leak = model.leaks.inject(sensored_pipe(model), 6.0, model.tick)
    run(model, 20)
    assert leak.confirm_tick is not None and leak.confirm_tick - leak.start_tick <= 20


def test_t8_coordinator_failure_stops_central_allocation(quiet_params) -> None:
    model = WaterNetworkModel(strategy="centralised", coordinator_failure_tick=50,
                              drought_severity=0.3, **quiet_params)
    run(model, 49)
    das = list(model.agents_by_type[DistributionAgent])
    assert any(abs(da.inlet_allocation() - model.static_share[da.zone]) > 1e-6 for da in das)
    run(model, 20)
    coord = next(iter(model.agents_by_type[CoordinationAgent]))
    assert coord.failed
    sent_after = [r for r in model.bus.log_rows() if r["sender"] == coord.unique_id and r["sent_at"] >= 50]
    assert sent_after == []
    for da in das:
        assert da.inlet_allocation() == model.static_share[da.zone]
