"""Leak Detection Agent: a deliberative agent with beliefs (leak probability per pipe)."""
from __future__ import annotations

import math
from typing import TYPE_CHECKING

import numpy as np

from ..messaging import Performative
from ..network import WaterNetwork
from ..protocols.consensus import ConsensusState
from ..protocols.contract_net import ContractNetManager, RepairTask, select_winner
from ..scenarios import TICKS_PER_DAY, TICKS_PER_HOUR, is_weekend
from .base import WaterAgent

if TYPE_CHECKING:
    from ..model import WaterNetworkModel


def logit(p: float) -> float:
    return math.log(p / (1.0 - p))


class LeakBeliefModel:
    """Sequential Bayesian leak detector over a set of pipes, fed by pressure readings.

    * **Expectation.** Expected pressure per sensor is a learned moving average per 15-minute time-of-day
      slot (weekdays and weekends separately), normalised by the zone's valve setting.
    * **Common mode.** Each tick, a zone's readings ``y`` are explained by ``α·expected + β·hops``
      (plus ``γ·expected·hops`` with 7+ sensors). Under uniform service the simplified hydraulics give
      exactly this form: ``α`` absorbs supply and valve changes, ``β`` the head-loss change when demand
      differs from the learned day, ``γ`` uneven service under shortage. Residual = fit − observed
      (positive when pressure is lower than expected).
    * **Adaptive noise.** Residuals are whitened by a noise level learned per sensor and hour of day, so
      the detector's threshold adapts to sensor noise and to the harder-to-predict demand peaks.
    * **Evidence.** For each pipe, the leak signature ``0.5^hops`` is projected through the same
      nuisance fit (a subspace matched filter / GLRT), so a leak partly absorbed by the fit is still seen.
      The Gaussian log-likelihood ratio of the statistic updates the pipe's log-odds:
      ``Λ ← clip(Λ + w·LLR, 0, cap)`` and ``P(leak) = σ(logit(prior) + Λ)``; ``w`` is the detector's
      confidence weighting (lowered after false alarms).
    """

    def __init__(self, net: WaterNetwork, pipes: list[int], sensor_nodes: list[int], *,
                 warmup: int = TICKS_PER_DAY, prior: float = 0.02, signal: float = 3.0,
                 max_step: float = 1.0, cap: float = 9.0, alpha: float = 0.3,
                 init_sigma: float = 1.0) -> None:
        self.net = net
        self.pipes = np.array(pipes, dtype=int)
        self.sensors = np.array(sensor_nodes, dtype=int)
        self.pipe_pos = {int(p): i for i, p in enumerate(self.pipes)}
        self.sensor_pos = {int(s): i for i, s in enumerate(self.sensors)}
        hops = net.pipe_hops[np.ix_(self.pipes, self.sensors)].astype(float) if len(self.sensors) else             np.zeros((len(self.pipes), 0))
        self.G = np.where(hops <= 3, 0.5 ** hops, 0.0)
        self.sensor_zone = net.zone_of[self.sensors]
        self.sensor_h = net.hops_from_inlet[self.sensors].astype(float)
        self.zone_idx = {int(z): np.flatnonzero(self.sensor_zone == z) for z in set(self.sensor_zone.tolist())}
        self.warmup = warmup
        self.learn_ticks = min(warmup, TICKS_PER_DAY)
        self.prior_logit = logit(prior)
        self.signal = signal
        self.max_step = max_step
        self.cap = cap
        self.alpha = alpha
        n = len(self.sensors)
        self.baseline = np.full((2, TICKS_PER_DAY, n), np.nan)
        self.var = np.full((2, 24, n), init_sigma ** 2)
        self.var_seen = np.zeros((2, 24, n), dtype=bool)
        self.var_n = np.zeros((2, 24, n))
        self.var_floor = 0.5 * init_sigma ** 2
        self.llr = np.zeros(len(self.pipes))
        self.last_inc = np.zeros(len(self.pipes))
        self.weight = 1.0
        self.last_z = np.zeros(n)
        self.last_used = 0

    @staticmethod
    def nuisance_basis(base: np.ndarray, h: np.ndarray) -> np.ndarray:
        """Columns of the common-mode model for one zone's sensors."""
        k = len(base)
        if k < 3 or np.ptp(h) == 0:
            return base[:, None]
        cols = [base, h, base * h] if k >= 7 else [base, h]
        return np.vstack(cols).T

    def update(self, tick: int, readings: dict[int, float], settings: dict[int, float]) -> None:
        """Absorb one tick of *received* readings (missing sensors are simply absent)."""
        n = len(self.sensors)
        obs = np.full(n, np.nan)
        for node, p in readings.items():
            i = self.sensor_pos.get(int(node))
            if i is not None:
                obs[i] = p
        setting = np.array([settings.get(int(z), 1.0) for z in self.sensor_zone])
        norm = obs / setting
        row, slot = int(is_weekend(tick)), tick % TICKS_PER_DAY
        hour = slot // TICKS_PER_HOUR
        own = self.baseline[row, slot]
        base = np.where(np.isnan(own), self.baseline[0, slot], own)
        if row == 1:
            fresh = ~self.var_seen[1, hour]
            self.var[1, hour, fresh] = 2.0 * self.var[0, hour, fresh]
            self.var_n[1, hour, fresh] = 1.0
            self.var_seen[1, hour, fresh] = True
        var = self.var[row, hour]
        have = ~np.isnan(norm)
        valid = have & ~np.isnan(base) & (base > 1.0)
        self.last_used = int(have.sum())
        if tick < self.learn_ticks or not valid.any():
            self._learn(row, slot, norm, have)
            return
        sigma = np.sqrt(var)
        r_w = np.zeros(n)
        lev = np.zeros(n)
        proj = np.zeros((n, n))
        used = np.zeros(n, dtype=bool)
        for idx in self.zone_idx.values():
            idx = idx[valid[idx]]
            if len(idx) < 2:
                continue
            a = self.nuisance_basis(base[idx], self.sensor_h[idx]) / sigma[idx, None]
            y = norm[idx] / sigma[idx]
            p = a @ np.linalg.pinv(a)
            r_w[idx] = p @ y - y
            lev[idx] = np.diag(p)
            proj[np.ix_(idx, idx)] = p
            used[idx] = True
        dof = np.sqrt(np.maximum(1.0 - lev, 0.05))
        z_score = np.where(used, r_w / dof, 0.0)
        self.last_z = z_score
        if tick >= self.warmup:
            g = self.G * (used / sigma)[None, :]
            g = g - g @ proj
            denom = np.sqrt((g ** 2).sum(axis=1))
            has = denom > 0.05
            stat = np.where(has, (g @ r_w) / np.where(has, denom, 1.0), 0.0)
            inc = np.clip(self.signal * stat - self.signal ** 2 / 2, -2 * self.max_step, self.max_step)
            self.last_inc = np.where(has, self.weight * inc, 0.0)
            self.llr = np.clip(self.llr + self.last_inc, 0.0, self.cap)
        adapt = used & (np.abs(z_score) < 4.0) & (lev < 0.95)
        e = np.clip(z_score, -3.0, 3.0) * sigma
        rate = np.maximum(0.05, 1.0 / (self.var_n[row, hour] + 2.0))
        var[adapt] = np.maximum(self.var_floor, (1 - rate[adapt]) * var[adapt] + rate[adapt] * e[adapt] ** 2)
        self.var_n[row, hour] += adapt
        self.var[row, hour] = var
        self.var_seen[row, hour] |= adapt
        quiet = used & (np.abs(z_score) < 2.5)
        self._learn(row, slot, norm, quiet | (have & np.isnan(own)))

    def _learn(self, row: int, slot: int, norm: np.ndarray, mask: np.ndarray) -> None:
        old = self.baseline[row, slot]
        new = np.where(np.isnan(old), norm, (1 - self.alpha) * old + self.alpha * norm)
        self.baseline[row, slot] = np.where(mask, new, old)

    def probability(self, llr: np.ndarray | float) -> np.ndarray:
        return 1.0 / (1.0 + np.exp(-(self.prior_logit + np.asarray(llr))))

    def llr_of(self, pipe: int) -> float:
        return float(self.llr[self.pipe_pos[pipe]])

    def increment_of(self, pipe: int) -> float:
        """This tick's weighted log-likelihood increment for ``pipe`` (0 if no nearby sensor)."""
        return float(self.last_inc[self.pipe_pos[pipe]])

    def reset_near(self, pipe: int, radius: int = 2) -> None:
        """Clear the evidence around a repaired or false-alarm pipe."""
        for i, p in enumerate(self.pipes):
            if self.net.pipe_distance(int(p), pipe) <= radius:
                self.llr[i] = 0.0


def pick_confirmations(probs: dict[int, float], threshold: float, busy: list[int],
                       net: WaterNetwork, radius: int = 2) -> list[int]:
    """Pipes above ``threshold``, highest first, skipping any within ``radius`` of a busy pipe."""
    chosen: list[int] = []
    for pipe, p in sorted(probs.items(), key=lambda kv: -kv[1]):
        if p < threshold:
            break
        if any(net.pipe_distance(pipe, b) <= radius for b in busy + chosen):
            continue
        chosen.append(pipe)
    return chosen


class LeakDetectionAgent(WaterAgent):
    """One per zone. Learns expected pressures, keeps leak beliefs, runs consensus with neighbouring
    zones on shared mains and manages repairs (Contract Net in the decentralised strategy).
    """

    role = "leak-detection"

    def __init__(self, model: WaterNetworkModel, zone: int) -> None:
        super().__init__(model, zone)
        net = model.net
        self.pipes = net.zone_pipes(zone)
        self.sensor_nodes = [int(s) for s in net.zone_nodes[zone] if net.has_sensor[s]]
        self.belief = LeakBeliefModel(net, self.pipes, self.sensor_nodes, warmup=model.p.warmup_ticks,
                                      init_sigma=max(0.5, model.p.sensor_noise))
        self.mains = [p for p in self.pipes if net.pipes[p].kind == "main"]
        self.main_partner = {m: next(z for z in net.pipes[m].zones if z != zone) for m in self.mains}
        self.neighbours = net.neighbours(zone)
        self.consensus = ConsensusState(eps=model.p.consensus_eps)
        self.fused: dict[int, float] = {}
        self.cnp = ContractNetManager(cfp_window=model.p.cfp_window)
        self.tasks: dict[str, RepairTask] = {}
        self.settings: dict[int, float] = {zone: 1.0}
        self.readings: dict[int, float] = {}
        self.confirmed = 0
        self.false_alarms = 0
        self.repaired = 0
        self._task_seq = 0

    # ------------------------------------------------------------------ beliefs
    def owns(self, pipe: int) -> bool:
        """Mains are managed by the lower-numbered zone to avoid duplicate repair tasks."""
        return min(self.model.net.pipes[pipe].zones) == self.zone

    def probabilities(self) -> dict[int, float]:
        """Current P(leak) for every pipe this agent watches (fused estimate on mains)."""
        llr = self.belief.llr.copy()
        for m, value in self.fused.items():
            llr[self.belief.pipe_pos[m]] = value
        probs = self.belief.probability(llr)
        return {int(p): float(probs[i]) for i, p in enumerate(self.belief.pipes)}

    def _boundary_pressure(self, main: int) -> float:
        net = self.model.net
        p = net.pipes[main]
        end = p.u if net.zone_of[p.u] == self.zone else p.v
        near = [(net.hop_dist[end, s], v) for s, v in self.readings.items()]
        near = [v for d, v in near if d <= 2]
        if near:
            return float(np.mean(near))
        return float(np.mean(list(self.readings.values()))) if self.readings else 40.0

    def observe(self) -> None:
        """Absorb readings and setting changes, update beliefs, start consensus, inform the DA."""
        self.readings = {int(m.content["node"]): float(m.content["pressure"]) for m in self.take("reading")}
        for m in self.take("setting"):
            self.settings[self.zone] = float(m.content["value"])
        if self.model.strategy == "centralised":
            return
        self.belief.update(self.model.tick, self.readings, self.settings)
        boundary = {m: self._boundary_pressure(m) for m in self.mains}
        if self.model.strategy != "decentralised":
            self.fused = {m: self.belief.llr_of(m) for m in self.mains}
        else:
            for m in self.mains:
                self.consensus.set_local(f"leak:{m}", self.belief.increment_of(m))
                self.consensus.set_local(f"bp:{m}", boundary[m])
            mean_p = float(np.mean(list(self.readings.values()))) if self.readings else \
                self.consensus.values.get("net:pressure", 40.0)
            self.consensus.set_local("net:pressure", mean_p)
            self._send_consensus()
        values = list(self.readings.values())
        self.send(self.model.directory.da[self.zone], Performative.INFORM, {
            "topic": "pressure", "min": min(values) if values else None,
            "max": max(values) if values else None, "mean": float(np.mean(values)) if values else None,
            "boundary": boundary})

    # ------------------------------------------------------------------ consensus
    def _send_consensus(self) -> None:
        for z in self.neighbours:
            main = self.model.net.main_between(self.zone, z)
            payload = {k: self.consensus.values[k] for k in (f"leak:{main}", f"bp:{main}", "net:pressure")}
            self.send(self.model.directory.lda[z], Performative.INFORM,
                      {"topic": "consensus", "values": payload, "degree": len(self.neighbours)},
                      conversation=f"consensus-{min(self.zone, z)}-{max(self.zone, z)}")

    def consensus_round(self, last: bool = False) -> None:
        """Absorb neighbours' last values, update, and (unless last) send the new values."""
        for m in self.take("consensus"):
            sender_zone = self.model.bus.zone_of(m.sender)
            self.consensus.receive(sender_zone, m.content["values"], int(m.content["degree"]))
        partners = {f"leak:{m}": [self.main_partner[m]] for m in self.mains}
        partners.update({f"bp:{m}": [self.main_partner[m]] for m in self.mains})
        partners["net:pressure"] = list(self.neighbours)
        self.consensus.round(partners, len(self.neighbours), metropolis={"net:pressure"})
        if last:
            self._fuse()
        else:
            self._send_consensus()

    def _fuse(self) -> None:
        """Sequential fusion on shared mains: the pair's summed evidence is 2 × the consensus average."""
        cap = self.belief.cap
        for m in self.mains:
            heard = (self.main_partner[m], f"leak:{m}") in self.consensus.received
            inc = self.consensus.values[f"leak:{m}"] * (2.0 if heard else 1.0)
            self.fused[m] = float(np.clip(self.fused.get(m, 0.0) + inc, 0.0, cap))

    # ------------------------------------------------------------------ repairs
    def _new_task(self, pipe: int, prob: float) -> RepairTask:
        self._task_seq += 1
        severity = float(max(0.0, self.belief.llr[self.belief.pipe_pos[pipe]]))
        return RepairTask(f"z{self.zone}-t{self._task_seq}", pipe, severity, self.unique_id,
                          self.model.tick, prob)

    def busy_pipes(self) -> list[int]:
        return [t.pipe for t in self.tasks.values()] + [c.task.pipe for c in self.cnp.open_calls.values()]

    def manage(self) -> None:
        """Handle crew replies, award open calls and open new repair tasks."""
        if self.model.strategy == "centralised":
            return
        self._handle_crew_messages()
        self._resolve_calls()
        probs = {p: v for p, v in self.probabilities().items() if self.owns(p)}
        for pipe in pick_confirmations(probs, self.model.p.confirm_threshold, self.busy_pipes(),
                                       self.model.net)[:1]:
            task = self._new_task(pipe, probs[pipe])
            self.confirmed += 1
            self.model.note_confirmation(pipe)
            if self.model.strategy == "decentralised":
                self._announce(task)
            else:
                crew = self.model.directory.crews[self.zone % len(self.model.directory.crews)]
                self.tasks[task.task_id] = task
                self.send(crew, Performative.REQUEST, self._task_content(task), conversation=task.task_id)

    @staticmethod
    def _task_content(task: RepairTask) -> dict:
        return {"topic": "repair", "task": task.task_id, "pipe": task.pipe, "severity": round(task.severity, 2)}

    def _announce(self, task: RepairTask) -> None:
        crews = list(self.model.directory.crews)
        self.cnp.announce(task, crews, self.model.tick)
        for crew in crews:
            self.send(crew, Performative.CFP, self._task_content(task), conversation=task.task_id)

    def _handle_crew_messages(self) -> None:
        for m in self.take("repair", (Performative.PROPOSE,)):
            self.cnp.bid(m.content["task"], m.sender, float(m.content["eta"]))
        for m in self.take("repair-done"):
            task = self.tasks.pop(m.content["task"], None)
            if task is not None:
                self.repaired += 1
                self.belief.weight = min(1.0, self.belief.weight + 0.05)
                self._reset(task.pipe)
        for m in self.take("repair", (Performative.FAILURE,)):
            task = self.tasks.pop(m.content["task"], None)
            if task is not None:
                self.false_alarms += 1
                self.belief.weight = max(0.4, self.belief.weight * 0.85)
                self._reset(task.pipe)

    def _reset(self, pipe: int) -> None:
        self.belief.reset_near(pipe)
        for m in self.mains:
            if self.model.net.pipe_distance(m, pipe) <= 2:
                self.fused[m] = 0.0

    def _resolve_calls(self) -> None:
        for call in self.cnp.ready(self.model.tick):
            winner = select_winner(call.bids)
            task = call.task
            if winner is None:
                self.cnp.close(task.task_id, None)
                call.task.created_at = self.model.tick
                new_call = self.cnp.announce(task, list(self.model.directory.crews), self.model.tick)
                new_call.rounds = call.rounds + 1
                for crew in new_call.invited:
                    self.send(crew, Performative.CFP, self._task_content(task), conversation=task.task_id)
                continue
            self.cnp.close(task.task_id, winner)
            self.tasks[task.task_id] = task
            for crew in call.bids:
                perf = Performative.ACCEPT if crew == winner else Performative.REJECT
                self.send(crew, perf, self._task_content(task), conversation=task.task_id)
