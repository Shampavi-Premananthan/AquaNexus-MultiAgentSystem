"""Maintenance Agent: a task-driven repair crew shared by all zones."""
from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

from ..messaging import Performative
from .base import WaterAgent

if TYPE_CHECKING:
    from ..model import WaterNetworkModel


@dataclass
class CrewJob:
    """A repair job the crew has committed to."""

    task_id: str
    pipe: int
    manager: int
    target: int


class MaintenanceAgent(WaterAgent):
    """Bids on repair calls by estimated completion time, travels along pipes, inspects, repairs and
    reports ``inform`` (done) or ``failure`` (false alarm) to the task manager.
    """

    role = "maintenance"

    def __init__(self, model: WaterNetworkModel, depot: int, index: int) -> None:
        super().__init__(model, None)
        self.index = index
        self.node = depot
        self.path: list[int] = []
        self.queue: list[CrewJob] = []
        self.current: CrewJob | None = None
        self.repair_left = 0
        self.leak = None
        self.completed = 0
        self.false_alarms = 0
        self.busy_ticks = 0

    # ------------------------------------------------------------------ planning
    def _target(self, pipe: int, start: int) -> int:
        p = self.model.net.pipes[pipe]
        d = self.model.net.hop_dist
        return p.u if d[start, p.u] <= d[start, p.v] else p.v

    def _travel(self, a: int, b: int) -> float:
        return float(self.model.net.hop_dist[a, b]) / self.model.p.crew_speed

    def estimate_completion(self, pipe: int) -> float:
        """Ticks until a new job on ``pipe`` would be finished, given current commitments."""
        repair = self.model.p.repair_time
        t, pos = 0.0, self.node
        if self.current is not None:
            if self.repair_left > 0:
                t += self.repair_left
            else:
                t += self._travel(pos, self.current.target) + repair
            pos = self.current.target
        for job in self.queue:
            t += self._travel(pos, job.target) + repair
            pos = job.target
        return t + self._travel(pos, self._target(pipe, pos)) + repair

    @property
    def workload(self) -> int:
        return len(self.queue) + (self.current is not None)

    def _job(self, content: dict, manager: int) -> CrewJob:
        pipe = int(content["pipe"])
        return CrewJob(content["task"], pipe, manager, self._target(pipe, self.node))

    # ------------------------------------------------------------------ step
    def step(self) -> None:
        for m in self.take("repair", (Performative.CFP,)):
            if self.workload <= 1:
                eta = self.estimate_completion(int(m.content["pipe"]))
                self.send(m.sender, Performative.PROPOSE,
                          {"topic": "repair", "task": m.content["task"], "eta": round(eta, 2)},
                          conversation=m.conversation)
        changed = False
        for m in self.take("repair", (Performative.ACCEPT, Performative.REQUEST)):
            self.queue.append(self._job(m.content, m.sender))
            changed = True
        self.take("repair", (Performative.REJECT,))
        for m in self.take("repair", (Performative.CANCEL,)):
            self.queue = [j for j in self.queue if j.task_id != m.content["task"]]
        changed |= self._act()
        if changed:
            self._report_status()

    def _act(self) -> bool:
        model = self.model
        if self.current is None and self.queue:
            self.current = self.queue.pop(0)
            self.current.target = self._target(self.current.pipe, self.node)
            self.path = model.path(self.node, self.current.target)[1:]
        if self.current is None:
            return False
        self.busy_ticks += 1
        job = self.current
        if self.repair_left > 0:
            self.repair_left -= 1
            if self.repair_left == 0:
                model.repair_leak(self.leak)
                self.completed += 1
                self.send(job.manager, Performative.INFORM,
                          {"topic": "repair-done", "task": job.task_id, "pipe": job.pipe,
                           "leak_pipe": self.leak.pipe}, conversation=job.task_id)
                self.current, self.leak = None, None
                return True
            return False
        for _ in range(model.p.crew_speed):
            if not self.path:
                break
            self.node = self.path.pop(0)
        if self.path:
            return False
        leak = model.find_leak_near(job.pipe)
        if leak is None:
            self.false_alarms += 1
            self.send(job.manager, Performative.FAILURE,
                      {"topic": "repair", "task": job.task_id, "pipe": job.pipe, "reason": "no leak found"},
                      conversation=job.task_id)
            self.current = None
            return True
        self.leak = leak
        model.start_repair(leak)
        self.repair_left = model.p.repair_time
        return False

    def _report_status(self) -> None:
        coord = self.model.directory.coordinator
        if coord is not None:
            self.send(coord, Performative.INFORM, {"topic": "crew-status", "node": self.node,
                                                   "workload": self.workload})
