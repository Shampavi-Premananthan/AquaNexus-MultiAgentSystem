"""WaterNetworkModel: setup, phased step, the three strategies and data collection."""
from __future__ import annotations

from dataclasses import dataclass, field

import mesa
import networkx as nx
import numpy as np

from .agents.coordination import CoordinationAgent
from .agents.demand import DemandAgent
from .agents.distribution import DistributionAgent
from .agents.leak_detection import LeakDetectionAgent
from .agents.maintenance import MaintenanceAgent
from .agents.sensor import SensorAgent
from .messaging import MessageBus
from .metrics import MetricsTracker, model_reporters
from .network import HydraulicResult, Hydraulics, generate_network
from .scenarios import TICKS_PER_DAY, DemandProcess, Leak, LeakProcess, SensorFailureProcess

STRATEGIES = ("centralised", "decentralised", "local-only")


@dataclass(frozen=True)
class Params:
    """All scenario parameters (see MODEL_SPEC.md)."""

    strategy: str = "decentralised"
    num_zones: int = 6
    num_junctions: int = 90
    sensor_coverage: float = 0.4
    sensor_noise: float = 0.5
    sensor_failure_rate: float = 0.0
    leak_rate_per_day: float = 0.5
    leak_scenario: str = "random"
    drought_severity: float = 0.0
    message_loss: float = 0.0
    message_delay: int = 0
    num_crews: int = 2
    repair_time: int = 8
    crew_speed: int = 3
    cfp_window: int = 2
    coordinator_failure_tick: int = 0
    suspect_threshold: float = 0.6
    confirm_threshold: float = 0.85
    consensus_eps: float = 0.3
    consensus_rounds: int = 3
    supply_factor: float = 1.4
    warmup_ticks: int = 2 * TICKS_PER_DAY
    max_ticks: int = 672
    log_messages: bool = True
    disruption_tick: int = 0
    disruption_duration: int = 48


@dataclass
class Directory:
    """Static "yellow pages": who to address in each zone. Contains ids only, never state."""

    lda: dict[int, int] = field(default_factory=dict)
    da: dict[int, int] = field(default_factory=dict)
    demand: dict[int, int] = field(default_factory=dict)
    crews: list[int] = field(default_factory=list)
    coordinator: int | None = None


class WaterNetworkModel(mesa.Model):
    """Self-organizing water distribution under network disruptions.

    One tick = 15 minutes. Each tick the environment advances (demand, leaks, sensor failures,
    hydraulics using the agents' current intentions), then agents act in phases with message
    delivery between phases: sense → forecast → observe → consensus → plan → coordinate →
    respond → decide → commit → manage repairs → crews.
    """

    def __init__(self, strategy: str = "decentralised", num_zones: int = 6, num_junctions: int = 90,
                 sensor_coverage: float = 0.4, sensor_noise: float = 0.5, sensor_failure_rate: float = 0.0,
                 leak_rate_per_day: float = 0.5, leak_scenario: str = "random",
                 drought_severity: float = 0.0, message_loss: float = 0.0, message_delay: int = 0,
                 num_crews: int = 2, repair_time: int = 8, crew_speed: int = 3, cfp_window: int = 2,
                 coordinator_failure_tick: int = 0, suspect_threshold: float = 0.6,
                 confirm_threshold: float = 0.85, consensus_eps: float = 0.3, consensus_rounds: int = 3,
                 supply_factor: float = 1.4, warmup_ticks: int = 2 * TICKS_PER_DAY, max_ticks: int = 672,
                 log_messages: bool = True, seed: int | None = None,
                 disruption_tick: int = 0, disruption_duration: int = 48) -> None:
        super().__init__(seed=seed)
        if strategy not in STRATEGIES:
            raise ValueError(f"strategy must be one of {STRATEGIES}")
        self.p = Params(strategy, int(num_zones), int(num_junctions), sensor_coverage, sensor_noise,
                        sensor_failure_rate, leak_rate_per_day, leak_scenario, drought_severity, message_loss,
                        int(message_delay), int(num_crews), int(repair_time), int(crew_speed), int(cfp_window),
                        int(coordinator_failure_tick), suspect_threshold, confirm_threshold, consensus_eps,
                        int(consensus_rounds), supply_factor, int(warmup_ticks), int(max_ticks), log_messages,
                        int(disruption_tick), int(disruption_duration))
        self.strategy = strategy
        self.np_rng = np.random.default_rng(self.random.getrandbits(64))
        net_seed, demand_seed, leak_seed, sensor_seed = self.np_rng.integers(0, 2**63 - 1, 4)
        self.net = generate_network(np.random.default_rng(net_seed), self.p.num_junctions, self.p.num_zones,
                                    sensor_coverage, supply_factor=supply_factor)
        net = self.net
        self.hydraulics = Hydraulics(net)
        base = net.zone_base_demand
        self.q_res = supply_factor * (1.0 - drought_severity) * float(base.sum())
        self.static_share = self.q_res * base / base.sum()
        self.inlet_capacity = 1.5 * supply_factor * base
        self.bus = MessageBus(self.random, message_loss, int(message_delay), keep_log=log_messages)
        self.demand_process = DemandProcess(net.base_demand, net.zone_of, net.zone_types,
                                            np.random.default_rng(demand_seed))
        self.leaks = LeakProcess(net.leak_pipes, net.mains, np.random.default_rng(leak_seed),
                                 leak_rate_per_day, leak_scenario, start_tick=self.p.warmup_ticks)
        self.sensor_failures = SensorFailureProcess(int(net.has_sensor.sum()), np.random.default_rng(sensor_seed),
                                                    sensor_failure_rate)
        if disruption_tick < 0 or disruption_duration < 1:
            raise ValueError("disruption_tick must be nonnegative and duration positive")
        self.tick = 0
        # A deterministic boundary-valve outage, not a full hydraulic pipe rupture.
        # Prefer a non-bridge main so that alternative physical links exist.
        bridges = {frozenset(e) for e in nx.bridges(net.zone_graph)}
        candidates = [m for m in net.mains if frozenset(net.pipes[m].zones) not in bridges]
        self.disruption_main = min(candidates or net.mains) if net.mains else None
        self.closed_mains: set[int] = set()
        self.disruption_events: list[tuple[int, str, int]] = []
        self.suspected: dict[int, float] = {}
        self._paths: dict[tuple[int, int], list[int]] = {}
        self._junctions = net.graph.subgraph(range(net.num_junctions))
        self._create_agents()
        self.state: HydraulicResult = self._solve(update_tanks=False)
        self.metrics = MetricsTracker()
        self.datacollector = mesa.DataCollector(model_reporters=model_reporters())

    # ------------------------------------------------------------------ setup
    def _create_agents(self) -> None:
        net = self.net
        self.directory = Directory()
        if self.strategy == "centralised":
            coord = CoordinationAgent(self, self.p.coordinator_failure_tick)
            self.directory.coordinator = coord.unique_id
        for z in range(net.num_zones):
            self.directory.lda[z] = LeakDetectionAgent(self, z).unique_id
            self.directory.da[z] = DistributionAgent(self, z).unique_id
            self.directory.demand[z] = DemandAgent(self, z).unique_id
        for k, node in enumerate(net.sensors):
            SensorAgent(self, int(net.zone_of[node]), int(node), k)
        self._depots: dict[int, int] = {}
        self.crews: dict[int, MaintenanceAgent] = {}
        for k in range(self.p.num_crews):
            depot = net.inlets[int(k * net.num_zones / max(1, self.p.num_crews)) % net.num_zones]
            crew = MaintenanceAgent(self, depot, k)
            self.crews[crew.unique_id] = crew
            self.directory.crews.append(crew.unique_id)
            self._depots[crew.unique_id] = depot

    # ------------------------------------------------------------------ environment services
    def available_neighbours(self, zone: int) -> list[int]:
        """Locally observable boundary-valve availability, not remote agent state."""
        return [z for z in self.net.neighbours(zone)
                if self.net.main_between(zone, z) not in self.closed_mains]

    def _advance_disruption(self) -> None:
        main = self.disruption_main
        if main is None or not self.p.disruption_tick:
            return
        if self.tick == self.p.disruption_tick:
            self.closed_mains.add(main)
            self.disruption_events.append((self.tick, "closed", main))
        elif self.tick == self.p.disruption_tick + self.p.disruption_duration:
            self.closed_mains.discard(main)
            self.disruption_events.append((self.tick, "reopened", main))

    def reading_receiver(self, zone: int) -> int | None:
        """Where a zone's sensors send readings under the current strategy."""
        if self.strategy == "centralised":
            return self.directory.coordinator
        return self.directory.lda[zone]

    def crew_depot(self, crew: int) -> int:
        return self._depots[crew]

    def path(self, a: int, b: int) -> list[int]:
        """Shortest path along pipes between two junctions (crews travel on it)."""
        key = (a, b)
        if key not in self._paths:
            self._paths[key] = nx.shortest_path(self._junctions, a, b)
        return list(self._paths[key])

    def find_leak_near(self, pipe: int, radius: int = 1) -> Leak | None:
        """Physical inspection: an active leak not already being repaired within ``radius`` pipes."""
        found = [(self.net.pipe_distance(pipe, lk.pipe), -lk.rate, lk.id, lk) for lk in self.leaks.leaks
                 if lk.active and not lk.under_repair]
        found = [f for f in found if f[0] <= radius]
        return min(found)[3] if found else None

    def start_repair(self, leak: Leak) -> None:
        leak.repair_start_tick = self.tick

    def repair_leak(self, leak: Leak) -> None:
        leak.repair_tick = self.tick

    def note_confirmation(self, pipe: int) -> None:
        """Observer hook: score a confirmation against the true leaks (agents never see the result)."""
        near = [lk for lk in self.leaks.leaks if lk.active and self.net.pipe_distance(pipe, lk.pipe) <= 1]
        new = [lk for lk in near if lk.confirm_tick is None]
        for lk in new:
            lk.confirm_tick = self.tick
        self.metrics.confirmation(bool(new), bool(near))

    # ------------------------------------------------------------------ observers
    def detectors(self) -> list:
        """Agents that hold leak beliefs under this strategy."""
        if self.strategy == "centralised":
            return list(self.agents_by_type.get(CoordinationAgent, []))
        return list(self.agents_by_type.get(LeakDetectionAgent, []))

    def _update_suspicions(self) -> None:
        threshold = self.p.suspect_threshold
        suspected: dict[int, float] = {}
        for det in self.detectors():
            for pipe, p in det.probabilities().items():
                if p >= threshold and p > suspected.get(pipe, 0.0):
                    suspected[pipe] = p
        self.suspected = suspected
        for lk in self.leaks.leaks:
            if lk.active and lk.first_suspect_tick is None and \
                    any(self.net.pipe_distance(pipe, lk.pipe) <= 1 for pipe in suspected):
                lk.first_suspect_tick = self.tick

    def consensus_error(self) -> float:
        """Mean |zone estimate − true mean of zone pressures| for the network-pressure consensus."""
        if self.strategy != "decentralised":
            return 0.0
        ldas = list(self.agents_by_type.get(LeakDetectionAgent, []))
        local = [np.mean(list(a.readings.values())) for a in ldas if a.readings]
        if not local:
            return 0.0
        target = float(np.mean(local))
        est = [a.consensus.values.get("net:pressure", target) for a in ldas]
        return float(np.mean(np.abs(np.array(est) - target)))

    def forecast_mape(self) -> float:
        agents = list(self.agents_by_type.get(DemandAgent, []))
        return float(np.mean([a.mape for a in agents])) if agents else 0.0

    # ------------------------------------------------------------------ step
    def _solve(self, update_tanks: bool = True) -> HydraulicResult:
        nz = self.net.num_zones
        setting, inlet, reserve = np.ones(nz), np.zeros(nz), np.zeros(nz)
        transfers: dict[int, tuple[int, int, float]] = {}
        for da in self.agents_by_type[DistributionAgent]:
            s, a, t, r = da.apply() if update_tanks else (1.0, self.static_share[da.zone], {}, 0.4)
            setting[da.zone], inlet[da.zone], reserve[da.zone] = s, a, r
            transfers.update(t)
        transfers = {m: t for m, t in transfers.items() if m not in self.closed_mains}
        inlet = np.minimum(inlet, self.inlet_capacity)
        if inlet.sum() > self.q_res:
            inlet *= self.q_res / inlet.sum()
        demand = self.demand_process.sample(self.tick)
        return self.hydraulics.solve(demand, setting, inlet, transfers, self.leaks.active_rates(), reserve,
                                     update_tanks=update_tanks)

    def _phase(self, cls: type, method: str, **kwargs) -> None:
        self.bus.deliver(self.tick)
        agents = self.agents_by_type.get(cls)
        if agents:
            agents.shuffle_do(method, **kwargs)

    def step(self) -> None:
        self._advance_disruption()
        self.bus.begin_tick(self.tick)
        self.leaks.step(self.tick)
        self.sensor_failures.step()
        self.state = self._solve()
        self._phase(SensorAgent, "sense")
        self._phase(DemandAgent, "forecast_step")
        self._phase(LeakDetectionAgent, "observe")
        if self.strategy == "decentralised":
            rounds = max(1, self.p.consensus_rounds)
            for r in range(rounds):
                self._phase(LeakDetectionAgent, "consensus_round", last=(r == rounds - 1))
        self._phase(DistributionAgent, "plan")
        self._phase(CoordinationAgent, "coordinate")
        self._phase(DistributionAgent, "respond")
        self._phase(DistributionAgent, "decide")
        self._phase(DistributionAgent, "commit")
        self._phase(LeakDetectionAgent, "manage")
        self._phase(MaintenanceAgent, "step")
        self._update_suspicions()
        self.metrics.record(self)
        self.datacollector.collect(self)
        self.tick += 1
        if self.tick >= self.p.max_ticks:
            self.running = False
