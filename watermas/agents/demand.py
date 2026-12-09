"""Demand Agent: learns the zone's daily demand profile and forecasts the next hours."""
from __future__ import annotations

from typing import TYPE_CHECKING

import numpy as np

from ..messaging import Performative
from ..scenarios import TICKS_PER_DAY, is_weekend
from .base import WaterAgent

if TYPE_CHECKING:
    from ..model import WaterNetworkModel

HORIZON = 8  # ticks = 2 hours


class DemandAgent(WaterAgent):
    """Exponential moving average of zone demand per 15-minute slot, kept separately for weekdays and
    weekends (adaptation). Forecast = last observation × learned profile ratio; before a slot is learned
    the forecast falls back to persistence.
    """

    role = "demand"

    def __init__(self, model: WaterNetworkModel, zone: int, alpha: float = 0.3) -> None:
        super().__init__(model, zone)
        self.alpha = alpha
        self.profile = np.full((2, TICKS_PER_DAY), np.nan)
        self.last_obs = 0.0
        self.forecast: list[float] = []
        self.abs_errors: list[float] = []
        self._pending: float | None = None

    def _slot_value(self, tick: int) -> float:
        return float(self.profile[int(is_weekend(tick)), tick % TICKS_PER_DAY])

    def learn(self, tick: int, observed: float) -> None:
        """Update the profile slot for ``tick`` with an observed zone demand."""
        row, slot = int(is_weekend(tick)), tick % TICKS_PER_DAY
        old = self.profile[row, slot]
        self.profile[row, slot] = observed if np.isnan(old) else (1 - self.alpha) * old + self.alpha * observed

    def predict(self, tick: int, steps: int = HORIZON) -> list[float]:
        """Forecast zone demand for ``tick+1 … tick+steps``."""
        now = self._slot_value(tick)
        out = []
        for k in range(1, steps + 1):
            nxt = self._slot_value(tick + k)
            if np.isnan(now) or np.isnan(nxt) or now <= 0:
                out.append(self.last_obs)
            else:
                out.append(0.5 * nxt + 0.5 * self.last_obs * nxt / now)
        return out

    def forecast_step(self) -> None:
        tick = self.model.tick
        observed = float(self.model.state.zone_demand[self.zone])
        if self._pending is not None and observed > 0:
            self.abs_errors.append(abs(self._pending - observed) / observed)
        self.last_obs = observed
        self.learn(tick, observed)
        self.forecast = self.predict(tick)
        self._pending = self.forecast[0]
        content = {"topic": "forecast", "zone": self.zone, "next": self.forecast[0],
                   "horizon": [round(f, 3) for f in self.forecast]}
        self.send(self.model.directory.da[self.zone], Performative.INFORM, content)
        if self.model.strategy == "centralised":
            self.send(self.model.directory.coordinator, Performative.INFORM, content)

    @property
    def mape(self) -> float:
        recent = self.abs_errors[-TICKS_PER_DAY:]
        return float(np.mean(recent)) if recent else 0.0
