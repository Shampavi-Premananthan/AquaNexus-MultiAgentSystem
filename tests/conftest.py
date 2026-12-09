"""Shared test helpers."""
from __future__ import annotations

import pytest

from watermas.model import WaterNetworkModel


def run(model: WaterNetworkModel, ticks: int) -> WaterNetworkModel:
    for _ in range(ticks):
        model.step()
    return model


def sensored_pipe(model: WaterNetworkModel) -> int:
    """An internal pipe with a sensor on one end, in a zone with at least four sensors."""
    net = model.net
    for p in net.pipes:
        if p.kind != "internal":
            continue
        zone = p.zones[0]
        if net.has_sensor[net.zone_nodes[zone]].sum() >= 4 and (net.has_sensor[p.u] or net.has_sensor[p.v]):
            return p.index
    raise AssertionError("no suitable pipe")


@pytest.fixture
def quiet_params() -> dict:
    """Default scenario without random leaks (tests inject their own)."""
    return {"leak_rate_per_day": 0.0, "seed": 7}
