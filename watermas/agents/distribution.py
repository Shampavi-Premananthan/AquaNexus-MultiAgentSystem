"""Distribution Agent: BDI-lite controller of a zone's valves, tank and water negotiations.

* Beliefs: forecast demand, sensed pressure range, tank level, leak estimate, inlet allocation.
* Desire: meet the zone's demand while keeping pressure within limits.
* Intention: the current valve plan (inlet head setting, tank reserve, boundary-valve transfers).
"""
from __future__ import annotations

from typing import TYPE_CHECKING, Any

from ..messaging import Performative
from ..network import P_HIGH, P_LOW
from ..protocols.allocation import Offer, WaterRequest, fair_split, select_offers, transfer_cost
from .base import WaterAgent

if TYPE_CHECKING:
    from ..model import WaterNetworkModel

SAFETY_MARGIN = 0.03
STALE_ALLOCATION = 4


class DistributionAgent(WaterAgent):
    """One per zone. Under shortage it negotiates water with neighbouring zones (§6.2)."""

    role = "distribution"

    def __init__(self, model: WaterNetworkModel, zone: int) -> None:
        super().__init__(model, zone)
        net = model.net
        self.neighbours = net.neighbours(zone)
        self.tank = net.tank_of_zone(zone)
        hospitals = int(net.hospital[net.zone_nodes[zone]].sum())
        self.priority = min(2.0, 1.0 + 0.5 * hospitals)
        static = float(model.static_share[zone])
        self.beliefs: dict[str, Any] = {
            "forecast": float(net.zone_base_demand[zone]), "horizon": [], "pmin": None, "pmax": None,
            "boundary": {}, "allocation": static, "allocation_tick": -10**6, "leak_est": 0.0,
        }
        self.desire = "meet demand within pressure limits"
        self.intention: dict[str, Any] = {"setting": 1.0, "tank_reserve": 0.4, "transfers": {}}
        self.balance = 0.0
        self.deficit = 0.0
        self.uncommitted = 0.0
        self.next_transfers: dict[int, tuple[int, int, float]] = {}
        self.received = 0.0
        self.given = 0.0
        self._throttled_at = -1

    # ------------------------------------------------------------------ helpers
    def inlet_allocation(self) -> float:
        """Central allocation if fresh, otherwise the static design share."""
        if self.model.strategy == "centralised" and \
                self.model.tick - self.beliefs["allocation_tick"] <= STALE_ALLOCATION:
            return float(self.beliefs["allocation"])
        return float(self.model.static_share[self.zone])

    def tank_available(self) -> float:
        t = self.tank
        if t is None:
            return 0.0
        return max(0.0, min(t.max_rate, t.level - self.intention["tank_reserve"] * t.capacity))

    def _absorb(self) -> None:
        for m in self.take("forecast"):
            self.beliefs["forecast"] = float(m.content["next"])
            self.beliefs["horizon"] = list(m.content["horizon"])
        for m in self.take("pressure"):
            self._set_pressure(m.content)
        for m in self.take("allocation"):
            self.beliefs["allocation"] = float(m.content["amount"])
            self.beliefs["allocation_tick"] = m.sent_at
            self._set_pressure(m.content)

    def _set_pressure(self, content: dict[str, Any]) -> None:
        if content.get("min") is not None:
            self.beliefs["pmin"], self.beliefs["pmax"] = float(content["min"]), float(content["max"])
        self.beliefs["boundary"].update({int(k): float(v) for k, v in content.get("boundary", {}).items()})
        self._throttle()

    def _throttle(self) -> None:
        """Pressure management: lower the head when high or excessive, boost when low."""
        if self._throttled_at == self.model.tick or self.beliefs["pmin"] is None:
            return
        self._throttled_at = self.model.tick
        pmin, pmax = self.beliefs["pmin"], self.beliefs["pmax"]
        s = self.intention["setting"]
        if pmax > P_HIGH - 2:
            s -= 0.03
        elif pmin < P_LOW + 3 and pmax < P_HIGH - 5:
            s += 0.03
        elif pmin > P_LOW + 15:
            s -= 0.02
        s = round(min(1.2, max(0.8, s)), 3)
        if s != self.intention["setting"]:
            self.intention["setting"] = s
            receiver = self.model.directory.coordinator if self.model.strategy == "centralised" \
                else self.model.directory.lda[self.zone]
            if receiver is not None:
                self.send(receiver, Performative.INFORM, {"topic": "setting", "zone": self.zone, "value": s})

    # ------------------------------------------------------------------ phases
    def plan(self) -> None:
        """Update beliefs, choose tank reserve, compute the balance and (if short) request water."""
        self._absorb()
        self.neighbours = self.model.available_neighbours(self.zone)
        state = self.model.state
        self.beliefs["leak_est"] = float(state.zone_leak[self.zone])
        forecast = self.beliefs["forecast"]
        horizon = self.beliefs["horizon"] or [forecast]
        alloc = self.inlet_allocation()
        peak_ahead = max(horizon) + self.beliefs["leak_est"] > alloc
        self.intention["tank_reserve"] = 0.15 if peak_ahead else 0.5
        self.next_transfers = {}
        need = forecast * (1 + SAFETY_MARGIN) + self.beliefs["leak_est"]
        self.balance = alloc + self.tank_available() - need
        self.deficit = max(0.0, -self.balance)
        spare_tank = self.tank_available() if self.tank and self.tank.level > 0.6 * self.tank.capacity else 0.0
        self.uncommitted = max(0.0, alloc + spare_tank - need) if self.deficit == 0 else 0.0
        strategy = self.model.strategy
        if strategy == "decentralised" and self.deficit > 1e-6:
            conv = f"water-z{self.zone}-t{self.model.tick}"
            for z in self.neighbours:
                self.send(self.model.directory.da[z], Performative.REQUEST,
                          {"topic": "water", "deficit": round(self.deficit, 4), "priority": self.priority,
                           "main": self.model.net.main_between(self.zone, z)}, conversation=conv)
        elif strategy == "centralised":
            self.send(self.model.directory.coordinator, Performative.INFORM, {
                "topic": "status", "zone": self.zone, "leak_est": self.beliefs["leak_est"],
                "tank_available": self.tank_available(), "setting": self.intention["setting"],
                "tank_level": self.tank.level / self.tank.capacity if self.tank else None})

    def respond(self) -> None:
        """Donor side: answer requests with proposals split by the fairness rule."""
        requests = self.take("water", (Performative.REQUEST,))
        requests = [m for m in requests if self.model.bus.zone_of(m.sender) in self.neighbours]
        if not requests:
            return
        if self.uncommitted <= 1e-6:
            for m in requests:
                self.send(m.sender, Performative.REJECT, {"topic": "water", "reason": "no surplus"},
                          conversation=m.conversation)
            return
        net = self.model.net
        reqs = [WaterRequest(self.model.bus.zone_of(m.sender), float(m.content["deficit"]),
                             float(m.content["priority"])) for m in requests]
        caps = {r.zone: net.pipes[net.main_between(self.zone, r.zone)].capacity for r in reqs}
        split = fair_split(self.uncommitted, reqs, caps)
        for m, r in zip(requests, reqs):
            amount = split.get(r.zone, 0.0)
            if amount <= 1e-6:
                self.send(m.sender, Performative.REJECT, {"topic": "water", "reason": "no share"},
                          conversation=m.conversation)
                continue
            main = net.main_between(self.zone, r.zone)
            self.send(m.sender, Performative.PROPOSE, {
                "topic": "water", "amount": round(amount, 4), "main": main,
                "boundary_pressure": self.beliefs["boundary"].get(main, 40.0)}, conversation=m.conversation)
        self.uncommitted -= sum(split.values())

    def decide(self) -> None:
        """Requester side: accept the cheapest offers until the deficit is covered."""
        proposals = self.take("water", (Performative.PROPOSE,))
        self.take("water", (Performative.REJECT,))
        proposals = [m for m in proposals if int(m.content["main"]) not in self.model.closed_mains]
        if not proposals:
            return
        net = self.model.net
        offers = []
        for m in proposals:
            main = int(m.content["main"])
            pressure = self.beliefs["boundary"].get(main, float(m.content["boundary_pressure"]))
            amount = float(m.content["amount"])
            offers.append(Offer(self.model.bus.zone_of(m.sender), amount,
                                transfer_cost(amount, net.pipes[main].capacity, pressure)))
        accepted, _ = select_offers(self.deficit, offers)
        for m, offer in zip(proposals, offers):
            amount = accepted.get(offer.donor, 0.0)
            perf = Performative.ACCEPT if amount > 0 else Performative.REJECT
            self.send(m.sender, perf, {"topic": "water", "amount": round(amount, 4), "main": m.content["main"]},
                      conversation=m.conversation)
        self.deficit = max(0.0, self.deficit - sum(accepted.values()))

    def commit(self) -> None:
        """Turn agreements (or central orders) into boundary-valve transfers for the next tick."""
        self._absorb()
        orders = self.take("water", (Performative.ACCEPT,)) + self.take("transfer", (Performative.REQUEST,))
        for m in orders:
            to_zone = int(m.content.get("to_zone", self.model.bus.zone_of(m.sender)))
            main = int(m.content["main"])
            amount = float(m.content["amount"])
            if amount > 0 and main not in self.model.closed_mains:
                prev = self.next_transfers.get(main, (self.zone, to_zone, 0.0))[2]
                self.next_transfers[main] = (self.zone, to_zone, prev + amount)
        self.take("water", (Performative.REJECT,))

    def apply(self) -> tuple[float, float, dict[int, tuple[int, int, float]], float]:
        """The intention executed by the environment this tick: setting, inlet, transfers, reserve."""
        transfers = self.next_transfers
        self.intention["transfers"] = transfers
        self.next_transfers = {}
        return self.intention["setting"], self.inlet_allocation(), transfers, self.intention["tank_reserve"]
