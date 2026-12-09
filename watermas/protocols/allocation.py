"""Water allocation rules (MODEL_SPEC.md §6.2 and the centralised baseline).

These are pure functions so the protocol logic can be tested without running the model.
"""
from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass


@dataclass(frozen=True)
class WaterRequest:
    """A zone's ``request``: forecast deficit (L/s) and priority (critical users)."""

    zone: int
    deficit: float
    priority: float


@dataclass(frozen=True)
class Offer:
    """A donor's ``propose``: amount offered and the transfer cost seen by the requester."""

    donor: int
    amount: float
    cost: float


def fair_split(surplus: float, requests: list[WaterRequest], caps: Mapping[int, float]) -> dict[int, float]:
    """Donor-side fairness rule.

    If the surplus covers every request, each requester gets its deficit (up to the pipe cap). Otherwise
    the surplus is split in proportion to ``deficit × priority``; any share freed by a pipe cap or a
    smaller deficit is redistributed among the others (water-filling), so no zone is starved.
    """
    want = {r.zone: min(r.deficit, caps.get(r.zone, float("inf"))) for r in requests if r.deficit > 0}
    if surplus <= 0 or not want:
        return {}
    if sum(want.values()) <= surplus:
        return {z: w for z, w in want.items() if w > 0}
    weight = {r.zone: r.deficit * r.priority for r in requests if r.zone in want}
    alloc = {z: 0.0 for z in want}
    remaining = surplus
    open_zones = set(want)
    while remaining > 1e-9 and open_zones:
        total_w = sum(weight[z] for z in open_zones)
        if total_w <= 0:
            break
        given = 0.0
        for z in list(open_zones):
            share = remaining * weight[z] / total_w
            take = min(share, want[z] - alloc[z])
            alloc[z] += take
            given += take
            if want[z] - alloc[z] <= 1e-9:
                open_zones.discard(z)
        remaining -= given
        if given <= 1e-12:
            break
    return {z: a for z, a in alloc.items() if a > 1e-9}


def select_offers(deficit: float, offers: list[Offer]) -> tuple[dict[int, float], list[int]]:
    """Requester side: accept offers cheapest first until the deficit is covered.

    Returns (accepted amounts by donor, rejected donors).
    """
    accepted: dict[int, float] = {}
    rejected: list[int] = []
    remaining = deficit
    for offer in sorted(offers, key=lambda o: (o.cost, o.donor)):
        if remaining <= 1e-9 or offer.amount <= 1e-9:
            rejected.append(offer.donor)
            continue
        take = min(offer.amount, remaining)
        accepted[offer.donor] = take
        remaining -= take
    return accepted, rejected


def transfer_cost(amount: float, capacity: float, boundary_pressure: float) -> float:
    """Cost of pulling ``amount`` through a main: utilisation plus a penalty for low boundary pressure."""
    utilisation = amount / max(capacity, 1e-9)
    return 1.0 + utilisation + max(0.0, 30.0 - boundary_pressure) / 30.0


def proportional_fair_allocation(total: float, need: Mapping[int, float], priority: Mapping[int, float],
                                 caps: Mapping[int, float]) -> dict[int, float]:
    """Central allocation: every zone gets the same priority-weighted service ratio (water-filling).

    Zone ``z`` receives ``min(cap_z, need_z, λ · priority_z · need_z)`` with ``λ`` chosen so the total
    equals ``total`` (or everyone gets their need when there is enough water).
    """
    want = {z: min(max(0.0, n), caps.get(z, float("inf"))) for z, n in need.items()}
    if sum(want.values()) <= total:
        return dict(want)
    lo, hi = 0.0, 1.0 / max(1e-9, min(priority.get(z, 1.0) for z in want))
    for _ in range(60):
        lam = 0.5 * (lo + hi)
        got = sum(min(want[z], lam * priority.get(z, 1.0) * max(0.0, need[z])) for z in want)
        if got > total:
            hi = lam
        else:
            lo = lam
    return {z: min(want[z], lo * priority.get(z, 1.0) * max(0.0, need[z])) for z in want}
