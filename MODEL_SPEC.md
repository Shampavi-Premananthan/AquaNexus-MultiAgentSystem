# MODEL_SPEC.md: Self-Organizing Multi-Agent System for Resilient Water Distribution During Network Disruptions

## 1. Problem and research question

Urban water distribution networks lose a large share of their water to leaks, face demand that changes through
the day, and have limited supply, especially in drought. The water authority must share the available water
fairly across zones, keep pressure in range, and find and repair leaks quickly, often with noisy or missing sensor data.

**Research question:** How can autonomous zones reorganize water-sharing agreements under disruptions, incomplete information and competing demands, compared with centralized and local-only control?

**Revision scope:** At `disruption_tick` (zero disables), a selected inter-zone boundary valve closes for `disruption_duration` ticks. The environment prevents transfers over it; distribution agents sense their available incident links and renegotiate with eligible neighbors. At reopening, the link becomes eligible again. This models temporary loss of transfer capacity, not hydraulic pipe rupture or multi-hop routing. The earlier model and historical experiments remain documented below.

Three strategies (`strategy` parameter):

| Strategy | Description |
|---|---|
| `centralised` | One Coordination Agent receives all zone reports, detects leaks from global data, allocates water and assigns repairs. Baseline |
| `decentralised` | No central agent. Zones run average consensus with neighbours, negotiate water transfers and allocate repairs by Contract Net |
| `local-only` | Each zone acts alone with no communication. Lower bound, shows the value of collaboration |

---

## 2. Lecture concepts to make visible (map each in `report/concepts-map.md`)

| Concept | Where |
|---|---|
| Agent properties: autonomy, reactivity, pro-activeness, social ability | Zone agents decide their own valve settings and bids; react to pressure drops; proactively request water before shortfall; communicate |
| Agent architectures | Sensor: reactive. Leak Detection: deliberative with beliefs (leak probability per pipe). Distribution: BDI-lite (belief: supply and demand; desire: meet demand within pressure limits; intention: current valve plan). Maintenance: task-driven |
| Environment | Partially observable (sensors only on some junctions), stochastic (noise, random leaks, demand), dynamic, networked |
| Communication | FIPA-style messages: inform, request, propose, accept-proposal, reject-proposal, cfp, failure |
| Coordination | Centralised vs decentralised vs none |
| Distributed consensus | Average consensus on leak likelihood and pressure estimates between neighbouring zones |
| Negotiation and cooperative resource allocation | Zones with a surplus offer water; zones with a deficit request; agreement by an iterative offer and accept protocol with a fairness rule |
| Task allocation | Contract Net for repair crews |
| Emergence | Fairness patterns, "starved" downstream zones, cascades where one leak lowers pressure in several zones |
| Robustness | Performance under sensor failure and message loss; coordinator failure in the centralised strategy |
| Adaptation | Demand agents learn the daily demand profile; leak detectors adapt their thresholds to sensor noise |

---

## 3. Messaging (`messaging.py`)

- `Message(id, sender, receiver, performative, content, conversation, sent_at, deliver_at)`.
- Performatives: `inform`, `request`, `propose`, `accept-proposal`, `reject-proposal`, `cfp`, `failure`, `cancel`.
- `MessageBus.send(...)` queues messages; `MessageBus.deliver(tick)` moves due messages to inboxes, dropping each with
  probability `message_loss`. Delay = `message_delay` ticks.
- Counters by performative; `export_log(path)` writes CSV (used to draw real sequence diagrams for the report).
- Agents only learn about other zones through messages.

---

## 4. Environment (`network.py`, `scenarios.py`)

**Network**: a generated graph of 60–120 junctions (parameter) grouped into 4–8 zones (parameter), built as clusters
(random geometric graphs per zone) joined by a few inter-zone mains with **boundary valves**. One reservoir and one
tank per 2–3 zones. Each junction has `elevation`, `base_demand`, `has_sensor` (probability `sensor_coverage`,
default 0.4). Each pipe has `capacity`, `length`, `leak_rate` (0 when healthy).

**Simplified hydraulics** (each tick, one tick = 15 minutes):
1. Supply available per zone = reservoir and tank outflow allocated to that zone + net inter-zone transfers through open valves.
2. Zone demand = sum of junction demands × the demand profile multiplier for the time of day × random noise.
3. Leak loss = sum of leak rates on the zone's pipes (leak rate grows slowly until repaired).
4. Delivered = min(demand, supply − leak loss), shared across junctions in proportion to demand, so junctions
   farther (in hops) from the zone inlet are served last when supply is short.
5. Junction pressure = `p_nominal × delivered_ratio − k × elevation − leak drop` (leak drop is larger near a leak
   and decays with hop distance), plus sensor noise when read. Clip to [0, p_max].
6. Tanks fill when supply is greater than demand and drain otherwise.

Pressure limits: low < 15 m, normal 15–60 m, high > 60 m (parameters).

**Demand profile**: two daily peaks (morning and evening) and a low at night; weekends shift peaks later.
**Leaks**: Poisson arrivals at `leak_rate_per_day` (default 0.5 per day across the network), random pipe,
random severity. Scenarios: `random`, `burst-main` (one big inter-zone main leak), `many-small`.
**Drought**: `drought_severity` 0–0.5 reduces reservoir supply by that fraction.
**Sensor failure**: each sensor fails (reports nothing) with probability `sensor_failure_rate` and recovers later.

---

## 5. Agents (per zone unless stated)

| Agent | Count | Behaviour |
|---|---|---|
| **Sensor Agent** | one per sensored junction | Reads noisy pressure and flow each tick; sends `inform` readings to its zone's Leak Detection Agent; goes silent when failed |
| **Leak Detection Agent** | one per zone | Keeps an expected pressure for each sensor (learned moving average by time of day). Residual = expected − observed. Maintains a leak probability per pipe from residuals of nearby sensors, using a simple Bayesian update. Shares zone-boundary estimates with neighbouring zones through consensus. Raises a suspicion when probability > `suspect_threshold` (0.6) and confirms at > `confirm_threshold` (0.85) |
| **Demand Agent** | one per zone | Forecasts the next hours of zone demand with an exponential moving average per time slot (learns the daily profile); sends `inform` forecasts to the Distribution Agent |
| **Distribution Agent** | one per zone | Decides boundary valve settings and tank use. Under shortage, starts allocation negotiation (§6.2). Keeps pressure in range by throttling when high |
| **Maintenance Agent** | `num_crews` crews (shared, not per zone) | Bids on repair tasks by travel time (hops) and current workload; travels along pipes; repair takes `repair_time` ticks; reports `inform` done |
| **Coordination Agent** | one, centralised strategy only | Receives all readings and forecasts; runs leak detection on pooled data; allocates water centrally by proportional fairness; assigns repairs to the nearest free crew. A `coordinator_failure_tick` parameter (0 = never) disables it, to show the single point of failure |

---

## 6. Protocols (`protocols/`)

### 6.1 Average consensus (decentralised leak and pressure estimates)
For boundary pipes and shared mains, neighbouring zones each hold an estimate `x_i` of leak probability.
Each round: `x_i ← x_i + ε Σ_{j∈N(i)} (x_j − x_i)` using the last received neighbour values (ε = 0.3, a few rounds per tick).
Lost messages mean the stale value is used. Show convergence in a plot and in the report.

### 6.2 Negotiated water allocation
Each tick in shortage:
1. Zones with a forecast deficit send `request` with `[deficit, priority]` to neighbours via boundary mains.
   Priority is higher for zones with critical users (a hospital flag on some junctions).
2. Zones with a surplus reply `propose` with an offer ≤ their surplus and ≤ pipe capacity.
3. A requester accepts offers in order of cost (fewest hops, least pressure loss) until its deficit is covered;
   it sends `accept-proposal` or `reject-proposal`.
4. **Fairness rule**: if total offers < total requests, each donor splits its surplus in proportion to the
   requesters' `deficit × priority`, so no zone is starved.
5. Agreed transfers open boundary valves next tick.

### 6.3 Contract Net for repairs
A Leak Detection Agent with a confirmed leak sends `cfp` to all crews with `[pipe, severity]`. Free or soon-free
crews reply `propose` with an estimated completion time. The manager awards the lowest, rejects the others, and
re-announces if there are no bids within `cfp_window` ticks. Crews report `failure` on false alarms, which lowers
the detector's confidence weighting.

---

## 7. Metrics (`metrics.py`) using Mesa `DataCollector`

- **Water loss %** = leak loss ÷ total supplied.
- **Non-revenue water** = loss + undelivered demand (for discussion).
- **Supply fairness**: Gini of delivered ÷ demanded across junctions (0 = perfectly fair); also minimum zone supply ratio.
- **Pressure compliance**: % of junction-ticks within limits.
- **Leak detection**: true positives, false positives, missed leaks; mean time to detect; mean time to repair.
- **Unmet demand %** and **critical-user unmet demand %**.
- **Communication cost**: messages per tick and per resolved leak.

---

## 8. Experiments (`experiments/run_experiments.py`, using `mesa.batch_run`)

Each run lasts 7 simulated days (672 ticks). Use 15–20 seeds per setting.

| Name | Varies | Shows |
|---|---|---|
| X-STRATEGY | strategy × drought (0, 0.2, 0.4) | Main comparison |
| X-SENSORS | strategy × sensor_coverage (0.2, 0.4, 0.6, 0.8) | Incomplete sensor information |
| X-FAILURE | strategy × sensor_failure_rate (0, 0.1, 0.2, 0.3) | Robustness to failing sensors |
| X-LOSS | centralised vs decentralised × message_loss (0, 0.1, 0.2, 0.3, 0.4) | Robustness to unreliable communication |
| X-COORD | centralised with coordinator_failure_tick (0, 300) vs decentralised | Single point of failure |
| X-CREWS | num_crews (1, 2, 4, 6) × strategy | Resource limits |
| X-SCALE | zones (4, 6, 8) × junctions (60, 90, 120) | Scalability and messages per tick |

`analyse.py` makes one figure per experiment with mean lines and 95% CI bands, using the dashboard palette
adapted for white backgrounds, and a summary table (CSV and Markdown) for the report.

---

## 9. Tests (`tests/`)

| ID | Test |
|---|---|
| T1 | Network: right numbers of junctions and zones; graph connected; each zone connected to a source |
| T2 | Hydraulics: with no leaks and supply ≥ demand, all demand is delivered and pressure is within limits |
| T3 | A leak lowers pressure most near the leak and adds to leak loss |
| T4 | Demand profile has two daily peaks and a night minimum |
| T5 | MessageBus: delay respected; loss 1.0 delivers nothing; counts and log correct |
| T6 | Same seed → identical runs (compare DataCollector frames) |
| T7 | Sensors stop reporting when failed; Leak Detection uses only received readings |
| T8 | Centralised: the coordinator detects an injected large leak within 20 ticks; coordinator failure stops central allocation |
| T9 | Consensus: with no loss, neighbour estimates converge to within 0.01 of their average |
| T10 | Allocation: a deficit zone next to a surplus zone receives water; the fairness rule splits proportionally when offers are short |
| T11 | Contract Net: the lowest bid wins; a false alarm produces `failure` and lowers detector confidence |
| T12 | Decentralised: an injected leak is detected and repaired within the run with default parameters |
| T13 | Local-only sends no inter-zone messages |
| T14 | Gini is 0 for equal supply ratios and in (0, 1) otherwise |
| T15 | Metrics are recorded every tick with no NaNs |
