"""Performance metrics (MODEL_SPEC.md §7), recorded every tick through Mesa's DataCollector.

The tracker is an *observer*: it reads the true environment state and the agents' beliefs to score
them. Agents never read it.
"""
from __future__ import annotations

from typing import TYPE_CHECKING

import numpy as np

from .messaging import PERFORMATIVES
from .network import P_HIGH, P_LOW
from .scenarios import TICKS_PER_HOUR

if TYPE_CHECKING:
    from .model import WaterNetworkModel


def gini(values: np.ndarray | list[float]) -> float:
    """Gini coefficient (0 = perfectly equal). Returns 0 for empty or all-zero input."""
    x = np.asarray(values, dtype=float)
    if x.size == 0:
        return 0.0
    mean = x.mean()
    if mean <= 0:
        return 0.0
    x = np.sort(x)
    n = x.size
    cum = np.cumsum(x)
    return float((n + 1 - 2 * (cum / cum[-1]).sum()) / n)


METRIC_NAMES: list[str] = [
    "water_lost_pct", "water_lost_tick_pct", "nrw_pct", "gini", "gini_mean", "min_zone_ratio",
    "min_zone_ratio_mean", "pressure_compliance_pct", "pressure_compliance_tick", "pressure_low_pct",
    "pressure_high_pct", "unmet_pct", "unmet_tick_pct", "critical_unmet_pct", "true_positives",
    "false_positives", "missed_leaks", "leaks_total", "leaks_active", "leaks_repaired",
    "mean_time_to_detect_h", "mean_time_to_repair_h", "messages_tick", "messages_total",
    "messages_per_tick", "messages_per_resolved_leak", "inter_zone_messages", "messages_dropped",
    "transfer_lps", "reservoir_draw_lps", "tank_level_pct", "consensus_error", "forecast_mape",
    "mean_pressure", "suspected_pipes",
] + [f"msg_{p}" for p in PERFORMATIVES]


class MetricsTracker:
    """Accumulates per-tick and cumulative KPIs."""

    def __init__(self) -> None:
        self.demand = 0.0
        self.delivered = 0.0
        self.leak = 0.0
        self.critical_demand = 0.0
        self.critical_delivered = 0.0
        self.p_ok = 0
        self.p_low = 0
        self.p_high = 0
        self.junction_ticks = 0
        self.gini_sum = 0.0
        self.min_ratio_sum = 0.0
        self.ticks = 0
        self.true_positives = 0
        self.false_positives = 0
        self.current: dict[str, float] = {name: 0.0 for name in METRIC_NAMES}

    def confirmation(self, matched_new: bool, matched_any: bool) -> None:
        if matched_new:
            self.true_positives += 1
        elif not matched_any:
            self.false_positives += 1

    @staticmethod
    def _censored_mean(model: WaterNetworkModel, attr: str) -> float:
        leaks = [lk for lk in model.leaks.leaks if lk.start_tick <= model.tick]
        if not leaks:
            return 0.0
        times = [((getattr(lk, attr) if getattr(lk, attr) is not None else model.tick) - lk.start_tick)
                 for lk in leaks]
        return float(np.mean(times)) / TICKS_PER_HOUR

    def record(self, model: WaterNetworkModel) -> None:
        s = model.state
        net = model.net
        self.ticks += 1
        dem, dlv, lk = float(s.demand.sum()), float(s.delivered.sum()), s.total_leak
        self.demand += dem
        self.delivered += dlv
        self.leak += lk
        crit = net.hospital
        self.critical_demand += float(s.demand[crit].sum())
        self.critical_delivered += float(s.delivered[crit].sum())
        low = int((s.pressure < P_LOW).sum())
        high = int((s.pressure > P_HIGH).sum())
        n = net.num_junctions
        self.p_low += low
        self.p_high += high
        self.p_ok += n - low - high
        self.junction_ticks += n
        g = gini(s.ratio)
        zone_ratio = s.zone_delivered / np.maximum(s.zone_demand, 1e-9)
        self.gini_sum += g
        self.min_ratio_sum += float(zone_ratio.min())
        supplied = self.delivered + self.leak
        leaks = model.leaks.leaks
        repaired = sum(1 for x in leaks if x.repair_tick is not None)
        bus = model.bus
        c = self.current
        c.update({
            "water_lost_pct": 100 * self.leak / supplied if supplied else 0.0,
            "water_lost_tick_pct": 100 * lk / (dlv + lk) if dlv + lk else 0.0,
            "nrw_pct": 100 * (self.leak + self.demand - self.delivered) / (self.demand + self.leak)
            if self.demand else 0.0,
            "gini": g, "gini_mean": self.gini_sum / self.ticks,
            "min_zone_ratio": float(zone_ratio.min()), "min_zone_ratio_mean": self.min_ratio_sum / self.ticks,
            "pressure_compliance_pct": 100 * self.p_ok / self.junction_ticks,
            "pressure_compliance_tick": 100 * (n - low - high) / n,
            "pressure_low_pct": 100 * self.p_low / self.junction_ticks,
            "pressure_high_pct": 100 * self.p_high / self.junction_ticks,
            "unmet_pct": 100 * (1 - self.delivered / self.demand) if self.demand else 0.0,
            "unmet_tick_pct": 100 * (1 - dlv / dem) if dem else 0.0,
            "critical_unmet_pct": 100 * (1 - self.critical_delivered / self.critical_demand)
            if self.critical_demand else 0.0,
            "true_positives": self.true_positives, "false_positives": self.false_positives,
            "missed_leaks": sum(1 for x in leaks if x.active and x.confirm_tick is None),
            "leaks_total": len(leaks), "leaks_active": sum(1 for x in leaks if x.active),
            "leaks_repaired": repaired,
            "mean_time_to_detect_h": self._censored_mean(model, "confirm_tick"),
            "mean_time_to_repair_h": self._censored_mean(model, "repair_tick"),
            "messages_tick": sum(bus.tick_sent.values()), "messages_total": bus.total_sent,
            "messages_per_tick": bus.total_sent / self.ticks,
            "messages_per_resolved_leak": bus.total_sent / repaired if repaired else float(bus.total_sent),
            "inter_zone_messages": bus.inter_zone_sent, "messages_dropped": sum(bus.dropped.values()),
            "transfer_lps": float(sum(a for _, _, a in s.transfers.values())),
            "reservoir_draw_lps": float(s.zone_inlet_used.sum()),
            "tank_level_pct": 100 * float(np.mean([t.level / t.capacity for t in net.tanks])),
            "consensus_error": model.consensus_error(),
            "forecast_mape": model.forecast_mape(),
            "mean_pressure": float(s.pressure.mean()),
            "suspected_pipes": len(model.suspected),
        })
        for p in PERFORMATIVES:
            c[f"msg_{p}"] = bus.tick_sent.get(p, 0)


def model_reporters() -> dict:
    """DataCollector reporters, one per metric."""
    return {name: (lambda m, n=name: m.metrics.current[n]) for name in METRIC_NAMES}
