"""Coordination Agent: the centralised baseline (and its single point of failure)."""
from __future__ import annotations

from typing import TYPE_CHECKING, Any

import numpy as np

from ..messaging import Performative
from ..protocols.allocation import proportional_fair_allocation
from ..protocols.contract_net import RepairTask
from .base import WaterAgent
from .leak_detection import LeakBeliefModel, pick_confirmations

if TYPE_CHECKING:
    from ..model import WaterNetworkModel


class CoordinationAgent(WaterAgent):
    """Receives every reading, forecast and zone status; detects leaks on the pooled data, allocates the
    reservoir by priority-weighted proportional fairness (plus transfer orders where inlet capacity
    binds) and assigns each confirmed leak to the nearest free crew.

    From ``failure_tick`` (if > 0) on it is silent: it ignores its inbox and sends nothing.
    """

    role = "coordination"

    def __init__(self, model: WaterNetworkModel, failure_tick: int = 0) -> None:
        super().__init__(model, None)
        net = model.net
        self.failure_tick = failure_tick
        self.failed = False
        self.belief = LeakBeliefModel(net, net.leak_pipes, [int(s) for s in net.sensors],
                                      warmup=model.p.warmup_ticks,
                                      init_sigma=max(0.5, model.p.sensor_noise))
        nz = net.num_zones
        self.forecast = net.zone_base_demand.astype(float).copy()
        self.status: dict[int, dict[str, Any]] = {z: {"leak_est": 0.0, "tank_available": 0.0} for z in range(nz)}
        self.settings: dict[int, float] = {z: 1.0 for z in range(nz)}
        self.crew_state: dict[int, dict[str, Any]] = {}
        self.tasks: dict[str, RepairTask] = {}
        self.readings: dict[int, float] = {}
        self.priority = {z: min(2.0, 1.0 + 0.5 * int(net.hospital[net.zone_nodes[z]].sum())) for z in range(nz)}
        self.allocation = dict(enumerate(model.static_share.tolist()))
        self.confirmed = 0
        self.false_alarms = 0
        self.repaired = 0
        self._seq = 0

    def probabilities(self) -> dict[int, float]:
        probs = self.belief.probability(self.belief.llr)
        return {int(p): float(probs[i]) for i, p in enumerate(self.belief.pipes)}

    def coordinate(self) -> None:
        tick = self.model.tick
        if self.failure_tick > 0 and tick >= self.failure_tick:
            self.failed = True
        if self.failed:
            self.model.bus.discard(self.unique_id)
            return
        self._absorb()
        self.belief.update(tick, self.readings, self.settings)
        self._allocate()
        self._handle_crews()
        self._assign_repairs()

    # ------------------------------------------------------------------ inputs
    def _absorb(self) -> None:
        self.readings = {int(m.content["node"]): float(m.content["pressure"]) for m in self.take("reading")}
        for m in self.take("forecast"):
            self.forecast[int(m.content["zone"])] = float(m.content["next"])
        for m in self.take("status"):
            z = int(m.content["zone"])
            self.status[z] = dict(m.content)
            self.settings[z] = float(m.content["setting"])
        for m in self.take("setting"):
            self.settings[int(m.content["zone"])] = float(m.content["value"])
        for m in self.take("crew-status"):
            self.crew_state[m.sender] = {"node": int(m.content["node"]), "workload": int(m.content["workload"])}

    # ------------------------------------------------------------------ allocation
    def _allocate(self) -> None:
        model, net = self.model, self.model.net
        nz = net.num_zones
        need = {z: self.forecast[z] * 1.03 + float(self.status[z].get("leak_est", 0.0))
                - 0.5 * float(self.status[z].get("tank_available", 0.0)) for z in range(nz)}
        caps = {z: float(model.inlet_capacity[z]) for z in range(nz)}
        alloc = proportional_fair_allocation(model.q_res, need, self.priority, caps)
        leftover = model.q_res - sum(alloc.values())
        for tank in net.tanks:
            level = self.status[tank.zone].get("tank_level")
            if level is not None and level < 0.9 and leftover > 0:
                extra = min(tank.max_rate, (0.9 - level) * tank.capacity, leftover,
                            caps[tank.zone] - alloc[tank.zone])
                alloc[tank.zone] += max(0.0, extra)
                leftover -= max(0.0, extra)
        orders: list[tuple[int, int, int, float]] = []
        for z in sorted(range(nz), key=lambda k: -self.priority[k]):
            short = need[z] - alloc[z]
            for nb in model.available_neighbours(z):
                if short <= 1e-6 or leftover <= 1e-6:
                    break
                main = net.main_between(z, nb)
                spare = caps[nb] - alloc[nb]
                amount = min(short, spare, leftover, net.pipes[main].capacity)
                if amount > 1e-6:
                    alloc[nb] += amount
                    leftover -= amount
                    short -= amount
                    orders.append((nb, z, main, amount))
        for z in range(nz):
            extra = min(leftover, max(0.0, 0.05 * need[z]), caps[z] - alloc[z])
            if extra > 0:
                alloc[z] += extra
                leftover -= extra
        self.allocation = alloc
        sensors_by_zone: dict[int, list[float]] = {}
        for node, p in self.readings.items():
            sensors_by_zone.setdefault(int(net.zone_of[node]), []).append(p)
        for z in range(nz):
            vals = sensors_by_zone.get(z, [])
            self.send(model.directory.da[z], Performative.INFORM, {
                "topic": "allocation", "amount": round(alloc[z], 4),
                "min": min(vals) if vals else None, "max": max(vals) if vals else None,
                "mean": float(np.mean(vals)) if vals else None}, conversation=f"alloc-t{model.tick}")
        for donor, to_zone, main, amount in orders:
            self.send(model.directory.da[donor], Performative.REQUEST, {
                "topic": "transfer", "to_zone": to_zone, "main": main, "amount": round(amount, 4)},
                conversation=f"alloc-t{model.tick}")

    # ------------------------------------------------------------------ repairs
    def _handle_crews(self) -> None:
        for m in self.take("repair-done"):
            task = self.tasks.pop(m.content["task"], None)
            if task is not None:
                self.repaired += 1
                self.belief.weight = min(1.0, self.belief.weight + 0.05)
                self.belief.reset_near(task.pipe)
        for m in self.take("repair", (Performative.FAILURE,)):
            task = self.tasks.pop(m.content["task"], None)
            if task is not None:
                self.false_alarms += 1
                self.belief.weight = max(0.4, self.belief.weight * 0.85)
                self.belief.reset_near(task.pipe)

    def _nearest_crew(self, pipe: int) -> int:
        net = self.model.net
        p = net.pipes[pipe]
        best, best_key = None, None
        for crew in self.model.directory.crews:
            state = self.crew_state.get(crew, {"node": self.model.crew_depot(crew), "workload": 0})
            dist = min(net.hop_dist[state["node"], p.u], net.hop_dist[state["node"], p.v])
            key = (state["workload"] > 0, state["workload"], dist, crew)
            if best_key is None or key < best_key:
                best, best_key = crew, key
        return int(best)

    def _assign_repairs(self) -> None:
        busy = [t.pipe for t in self.tasks.values()]
        probs = self.probabilities()
        for pipe in pick_confirmations(probs, self.model.p.confirm_threshold, busy, self.model.net)[:2]:
            self._seq += 1
            llr = self.belief.llr_of(pipe)
            task = RepairTask(f"c-t{self._seq}", pipe, llr, self.unique_id, self.model.tick, probs[pipe])
            self.tasks[task.task_id] = task
            self.confirmed += 1
            self.model.note_confirmation(pipe)
            crew = self._nearest_crew(pipe)
            state = self.crew_state.setdefault(crew, {"node": self.model.crew_depot(crew), "workload": 0})
            state["workload"] += 1
            self.send(crew, Performative.REQUEST, {"topic": "repair", "task": task.task_id, "pipe": pipe,
                                                   "severity": round(llr, 2)}, conversation=task.task_id)
