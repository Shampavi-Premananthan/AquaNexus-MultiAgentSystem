"""Stochastic environment processes: demand profiles, leaks, drought and sensor failures."""
from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np

TICKS_PER_DAY = 96          # one tick = 15 minutes
TICKS_PER_HOUR = 4
ZONE_TYPES = ("residential", "commercial", "mixed")
LEAK_SCENARIOS = ("random", "burst-main", "many-small")


def _bump(hour: np.ndarray, centre: float, width: float) -> np.ndarray:
    """Periodic Gaussian bump on the 24-hour clock."""
    d = (hour - centre + 12.0) % 24.0 - 12.0
    return np.exp(-0.5 * (d / width) ** 2)


def _raw_profile(zone_type: str, hour: np.ndarray, weekend: bool) -> np.ndarray:
    shift = 1.5 if weekend else 0.0
    morning = 0.75 if weekend else 1.0
    if zone_type == "residential":
        return (0.40 + morning * 0.85 * _bump(hour, 7.25 + shift, 1.3)
                + 0.95 * _bump(hour, 19.5 + shift * 0.5, 1.6) + 0.35 * _bump(hour, 13.0, 2.5))
    if zone_type == "commercial":
        level = 0.5 if weekend else 1.0
        return (0.30 + level * (0.70 * _bump(hour, 10.0 + shift, 2.2) + 0.75 * _bump(hour, 15.5, 2.4))
                + 0.25 * _bump(hour, 19.0, 1.5))
    return 0.5 * (_raw_profile("residential", hour, weekend) + _raw_profile("commercial", hour, weekend))


_HOURS = np.arange(TICKS_PER_DAY) / TICKS_PER_HOUR
_TABLE: dict[tuple[str, bool], np.ndarray] = {}
for _zt in ZONE_TYPES:
    _norm = _raw_profile(_zt, _HOURS, False).mean()
    for _we in (False, True):
        _TABLE[(_zt, _we)] = _raw_profile(_zt, _HOURS, _we) / _norm


def is_weekend(tick: int) -> bool:
    """Days 5 and 6 of each week (day 0 = Monday) are the weekend."""
    return (tick // TICKS_PER_DAY) % 7 >= 5


def demand_multiplier(zone_type: str, tick: int) -> float:
    """Demand profile multiplier for ``zone_type`` at ``tick`` (weekday mean = 1)."""
    return float(_TABLE[(zone_type, is_weekend(tick))][tick % TICKS_PER_DAY])


def daily_profile(zone_type: str, weekend: bool = False) -> np.ndarray:
    """The 96-slot profile for one day."""
    return _TABLE[(zone_type, weekend)].copy()


@dataclass
class DemandProcess:
    """Junction demand = base × profile × zone-level AR(1) noise × junction noise."""

    base_demand: np.ndarray
    zone_of: np.ndarray
    zone_types: list[str]
    rng: np.random.Generator
    junction_noise: float = 0.05
    zone_noise: float = 0.04
    _zone_ar: np.ndarray = field(init=False)

    def __post_init__(self) -> None:
        self._zone_ar = np.zeros(len(self.zone_types))

    def sample(self, tick: int) -> np.ndarray:
        """Demand of every junction (L/s) at ``tick``."""
        self._zone_ar = 0.9 * self._zone_ar + self.rng.normal(0, self.zone_noise * np.sqrt(1 - 0.81),
                                                            len(self._zone_ar))
        mult = np.array([demand_multiplier(zt, tick) for zt in self.zone_types])
        zone_factor = mult * (1.0 + self._zone_ar)
        noise = self.rng.lognormal(0.0, self.junction_noise, len(self.base_demand))
        return self.base_demand * zone_factor[self.zone_of] * noise


@dataclass
class Leak:
    """A true leak on a pipe. Detection milestones are filled in by the metrics observer."""

    id: int
    pipe: int
    rate: float
    start_tick: int
    growth: float = 0.001
    first_suspect_tick: int | None = None
    confirm_tick: int | None = None
    repair_start_tick: int | None = None
    repair_tick: int | None = None

    @property
    def active(self) -> bool:
        return self.repair_tick is None

    @property
    def under_repair(self) -> bool:
        return self.repair_start_tick is not None and self.repair_tick is None


@dataclass
class LeakProcess:
    """Poisson leak arrivals, slow growth and the named scenarios."""

    leak_pipes: list[int]
    main_pipes: list[int]
    rng: np.random.Generator
    rate_per_day: float = 0.5
    scenario: str = "random"
    start_tick: int = 96
    leaks: list[Leak] = field(default_factory=list)

    def __post_init__(self) -> None:
        if self.scenario not in LEAK_SCENARIOS:
            raise ValueError(f"unknown leak scenario {self.scenario!r}")
        self._burst_done = False

    @property
    def active(self) -> list[Leak]:
        return [lk for lk in self.leaks if lk.active]

    def active_rates(self) -> dict[int, float]:
        """Current leak rate per pipe (L/s)."""
        rates: dict[int, float] = {}
        for lk in self.leaks:
            if lk.active:
                rates[lk.pipe] = rates.get(lk.pipe, 0.0) + lk.rate
        return rates

    def inject(self, pipe: int, rate: float, tick: int) -> Leak:
        """Create a leak on ``pipe`` now (used by tests and the burst scenario)."""
        leak = Leak(len(self.leaks), pipe, rate, tick)
        self.leaks.append(leak)
        return leak

    def _severity(self) -> float:
        if self.scenario == "many-small":
            return float(self.rng.uniform(0.4, 1.5))
        u = self.rng.random()
        if u < 0.6:
            return float(self.rng.uniform(0.6, 2.0))
        if u < 0.92:
            return float(self.rng.uniform(2.0, 4.5))
        return float(self.rng.uniform(4.5, 9.0))

    def step(self, tick: int) -> list[Leak]:
        """Grow active leaks and create new ones. Returns the new leaks."""
        for lk in self.leaks:
            if lk.active:
                lk.rate *= 1.0 + lk.growth
        if tick < self.start_tick:
            return []
        new: list[Leak] = []
        if self.scenario == "burst-main" and not self._burst_done and tick >= self.start_tick + 24:
            pipe = int(self.rng.choice(self.main_pipes))
            new.append(self.inject(pipe, float(self.rng.uniform(12.0, 18.0)), tick))
            self._burst_done = True
        rate = self.rate_per_day * (4.0 if self.scenario == "many-small" else 1.0)
        busy = {lk.pipe for lk in self.leaks if lk.active}
        for _ in range(int(self.rng.poisson(rate / TICKS_PER_DAY))):
            pipe = int(self.rng.choice(self.leak_pipes))
            if pipe not in busy:
                new.append(self.inject(pipe, self._severity(), tick))
                busy.add(pipe)
        return new


@dataclass
class SensorFailureProcess:
    """Two-state Markov chain per sensor.

    ``failure_rate`` is the long-run fraction of time a sensor is failed; failures last
    ``mean_duration`` ticks on average.
    """

    num_sensors: int
    rng: np.random.Generator
    failure_rate: float = 0.0
    mean_duration: float = 48.0
    failed: np.ndarray = field(init=False)

    def __post_init__(self) -> None:
        self.failed = self.rng.random(self.num_sensors) < self.failure_rate
        f = min(self.failure_rate, 0.95)
        self._p_recover = 1.0 / self.mean_duration
        self._p_fail = self._p_recover * f / (1.0 - f) if f > 0 else 0.0

    def step(self) -> None:
        u = self.rng.random(self.num_sensors)
        recover = self.failed & (u < self._p_recover)
        fail = ~self.failed & (u < self._p_fail)
        self.failed = (self.failed & ~recover) | fail
