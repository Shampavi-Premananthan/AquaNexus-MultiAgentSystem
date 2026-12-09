"""Sensor Agent: a purely reactive agent on one junction."""
from __future__ import annotations

from typing import TYPE_CHECKING

from ..messaging import Performative
from .base import WaterAgent

if TYPE_CHECKING:
    from ..model import WaterNetworkModel


class SensorAgent(WaterAgent):
    """Reads noisy pressure and flow each tick and ``inform``s its zone's detector.

    In the centralised strategy the readings go to the Coordination Agent instead. A failed sensor
    sends nothing.
    """

    role = "sensor"

    def __init__(self, model: WaterNetworkModel, zone: int, node: int, index: int) -> None:
        super().__init__(model, zone)
        self.node = node
        self.index = index
        self.last_pressure: float | None = None

    @property
    def failed(self) -> bool:
        return bool(self.model.sensor_failures.failed[self.index])

    def sense(self) -> None:
        if self.failed:
            self.last_pressure = None
            return
        state = self.model.state
        rng = self.model.np_rng
        pressure = float(state.pressure[self.node] + rng.normal(0.0, self.model.p.sensor_noise))
        flow = float(state.delivered[self.node] * (1.0 + rng.normal(0.0, 0.03)))
        self.last_pressure = pressure
        receiver = self.model.reading_receiver(self.zone)
        if receiver is not None:
            self.send(receiver, Performative.INFORM,
                      {"topic": "reading", "node": self.node, "pressure": pressure, "flow": flow})
