"""Contract Net Protocol for repair tasks (MODEL_SPEC.md §6.3).

The manager (a zone's Leak Detection Agent) announces a ``cfp``; crews ``propose`` an estimated
completion time; the manager awards the lowest bid with ``accept-proposal``, sends ``reject-proposal``
to the others, and re-announces when nobody bid within ``cfp_window`` ticks.
"""
from __future__ import annotations

from dataclasses import dataclass, field


@dataclass
class RepairTask:
    """A confirmed suspected leak to be inspected and repaired."""

    task_id: str
    pipe: int
    severity: float
    manager: int
    created_at: int
    probability: float = 0.0


@dataclass
class OpenCall:
    """An announced task waiting for bids."""

    task: RepairTask
    announced_at: int
    invited: set[int]
    bids: dict[int, float] = field(default_factory=dict)
    rounds: int = 1


def select_winner(bids: dict[int, float]) -> int | None:
    """Lowest estimated completion time wins; ties go to the lowest crew id."""
    if not bids:
        return None
    return min(bids, key=lambda crew: (bids[crew], crew))


@dataclass
class ContractNetManager:
    """Manager-side bookkeeping of open calls for proposals."""

    cfp_window: int = 2
    open_calls: dict[str, OpenCall] = field(default_factory=dict)
    awarded: dict[str, int] = field(default_factory=dict)

    def announce(self, task: RepairTask, crews: list[int], tick: int) -> OpenCall:
        call = OpenCall(task, tick, set(crews))
        self.open_calls[task.task_id] = call
        return call

    def bid(self, task_id: str, crew: int, eta: float) -> None:
        call = self.open_calls.get(task_id)
        if call is not None:
            call.bids[crew] = eta

    def ready(self, tick: int) -> list[OpenCall]:
        """Calls that have all bids or whose window has expired."""
        return [c for c in self.open_calls.values()
                if c.bids.keys() >= c.invited or tick - c.announced_at >= self.cfp_window]

    def close(self, task_id: str, winner: int | None) -> None:
        self.open_calls.pop(task_id, None)
        if winner is not None:
            self.awarded[task_id] = winner
