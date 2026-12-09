"""Average consensus (MODEL_SPEC.md §6.1).

Each participant holds ``x_i`` and repeatedly applies ``x_i ← x_i + Σ_j w_ij (x_j − x_i)`` with the last
value received from each neighbour ``j``. Lost or delayed messages simply mean a stale ``x_j`` is used.
For a pair of zones sharing one main, ``w_ij = ε``. On the zone graph the Metropolis weight
``min(ε, 1 / (1 + max(d_i, d_j)))`` is used so that the iteration converges for any degree.
"""
from __future__ import annotations

from collections.abc import Hashable, Mapping
from dataclasses import dataclass, field


def consensus_update(x_i: float, neighbour_values: Mapping[Hashable, float],
                     weights: Mapping[Hashable, float] | float) -> float:
    """One consensus round for one participant."""
    total = 0.0
    for j, x_j in neighbour_values.items():
        w = weights if isinstance(weights, float | int) else weights[j]
        total += w * (x_j - x_i)
    return x_i + total


def metropolis_weight(deg_i: int, deg_j: int, eps: float = 0.3) -> float:
    """Convergence-safe weight for an edge between nodes of degree ``deg_i`` and ``deg_j``."""
    return min(eps, 1.0 / (1.0 + max(deg_i, deg_j)))


@dataclass
class ConsensusState:
    """Consensus variables held by one agent.

    ``values[key]`` is the agent's own estimate. ``received[(neighbour, key)]`` is the last value heard
    from that neighbour, ``degrees[neighbour]`` its last reported degree.
    """

    eps: float = 0.3
    values: dict[Hashable, float] = field(default_factory=dict)
    received: dict[tuple[Hashable, Hashable], float] = field(default_factory=dict)
    degrees: dict[Hashable, int] = field(default_factory=dict)

    def set_local(self, key: Hashable, value: float) -> None:
        """Restart a variable from the agent's own local measurement."""
        self.values[key] = float(value)

    def receive(self, neighbour: Hashable, payload: Mapping[Hashable, float], degree: int) -> None:
        for key, value in payload.items():
            self.received[(neighbour, key)] = float(value)
        self.degrees[neighbour] = degree

    def round(self, partners: Mapping[Hashable, list[Hashable]], own_degree: int,
              metropolis: set[Hashable] | None = None) -> None:
        """Apply one update to every key. ``partners[key]`` lists the neighbours sharing that key."""
        metropolis = metropolis or set()
        new: dict[Hashable, float] = {}
        for key, x in self.values.items():
            neigh = {j: self.received[(j, key)] for j in partners.get(key, []) if (j, key) in self.received}
            if not neigh:
                new[key] = x
                continue
            if key in metropolis:
                w = {j: metropolis_weight(own_degree, self.degrees.get(j, own_degree), self.eps) for j in neigh}
            else:
                w = {j: self.eps for j in neigh}
            new[key] = consensus_update(x, neigh, w)
        self.values.update(new)
