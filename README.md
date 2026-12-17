# AquaNexus

**A multi-agent simulation of water distribution under resource shortages, leaks, and temporary network disruptions.**

AquaNexus models a water network as connected distribution zones whose autonomous agents monitor local conditions, detect leaks, coordinate repairs, and allocate water. It compares decentralized coordination with a centralized baseline and a local-only strategy using repeatable simulation runs.

> **Scope:** This is an educational research simulation, not an operational hydraulic model or a tool for controlling real water infrastructure. Its simplified hydraulics and documented assumptions are intended to support comparisons of agent coordination strategies.

## Contents

- [Research question](#research-question)
- [Capabilities](#capabilities)
- [System design](#system-design)
- [Boundary-link disruption model](#boundary-link-disruption-model)
- [Dashboard](#dashboard)
- [Getting started](#getting-started)
- [Running experiments](#running-experiments)
- [Historical results](#historical-results)
- [Limitations](#limitations)
- [Repository structure](#repository-structure)
- [Further documentation](#further-documentation)

## Research question

How do autonomous water-distribution zones coordinate water sharing and incident response when they have local information, changing demand, unreliable communications, and a temporarily unavailable transfer link? How does decentralized coordination compare with centralized control and independent zone-level decisions?

The project compares three strategies under the same seeded scenarios:

| Strategy | Coordination approach |
|---|---|
| `centralised` | A Coordination Agent collects reports, allocates water, detects leaks using pooled data, and assigns repair crews. It is the baseline and a potential single point of failure. |
| `decentralised` | Zone agents exchange messages with neighbors, reach consensus on shared observations, negotiate water transfers, and allocate repairs using Contract Net. There is no central coordinator. |
| `local-only` | Zones act independently without inter-zone communication. This provides a lower-bound comparison for the value of coordination. |

No strategy is assumed to perform best in every scenario; outcomes depend on factors such as drought severity, sensor availability, and message loss.

## Capabilities

- **Generated network:** a connected NetworkX graph with 60–120 junctions, 4–8 zones, a reservoir, storage tanks, and inter-zone mains.
- **Zone-level agents:** sensing, adaptive demand forecasting, leak detection, distribution control, and repair crews.
- **Explicit communication:** a message bus with per-agent inboxes, FIPA-style performatives, configurable delivery delay and loss, counters, and an exportable message log.
- **Distributed protocols:** average consensus for shared estimates, negotiated water allocation, and Contract Net repair assignment.
- **Disruption scenarios:** configurable temporary closure and recovery of a boundary transfer link.
- **Interactive dashboard:** a SolaraViz interface to inspect the network, zone service levels, performance metrics, leak timelines, and agent messages.
- **Repeatable experiments:** seeded runs and paired strategy comparisons, with CSV data and analysis figures.

The physical model advances in 15-minute ticks. It simulates demand profiles, pressure-dependent leakage, sensor noise and failures, reservoir drought, tank storage, and crew travel and repair. Hydraulics are deliberately simplified; see [Limitations](#limitations).

## System design

### Agent responsibilities

| Agent | Responsibility |
|---|---|
| Sensor | Reads local pressure and flow, adds measurement noise, and reports to its zone's detector (or the central coordinator in the centralized strategy). |
| Leak Detection | Learns expected pressure patterns, maintains leak beliefs, and initiates suspicion and repair workflows. In decentralized mode it shares relevant boundary evidence with neighboring zones. |
| Demand | Learns daily demand patterns and forecasts demand for its zone. |
| Distribution | Controls local pressure and storage decisions; decentralized agents also request and offer water to eligible neighbors. |
| Maintenance | Travels to assigned pipes, inspects for leaks, performs repairs, and reports completion or a false alarm. |
| Coordination | Exists only in the centralized strategy. It pools reports, allocates water, and assigns repairs. |

### Communication and protocols

Agents communicate through the `MessageBus`; cross-zone information is exchanged through messages rather than direct access to other zones' private state.

| Protocol | Purpose |
|---|---|
| Average consensus | Share leak evidence and pressure estimates between neighboring zones. |
| Water negotiation | Exchange requests, offers, and accept/reject responses when zones forecast a shortage. |
| Contract Net | Request crew bids for confirmed repairs and award the task to the lowest estimated completion time. |

Messages may be delayed or dropped according to the scenario parameters. Agents act on the information they receive, so communication conditions can affect coordination outcomes.

### Reproducibility

The model accepts a seed and derives its random processes from it, including network generation, demand, leaks, and sensor failures. Experiments reuse the same seeds across settings to support paired comparisons. Model defaults and implementation decisions are documented in [DECISIONS.md](./DECISIONS.md).

## Boundary-link disruption model

The resilience revision models a **temporary boundary-valve closure**. During the configured outage, the affected link is unavailable for inter-zone water transfers; distribution agents refresh their eligible neighbors and can renegotiate with the remaining neighbors. The link becomes available again when the outage ends.

This is a transfer-capacity disruption—not a pipe rupture, hydraulic isolation event, or multi-hop rerouting model. Leak-detection communication is separate from physical transfer-link availability. The dashboard defaults to an outage beginning at tick 240 and lasting 48 ticks; direct `WaterNetworkModel` construction defaults to no outage unless `disruption_tick` is set.

The outage scenario has a separate experiment script. The historical experiment results and included media predate this revision and should not be treated as evidence of its performance. See [report/resilience.md](./report/resilience.md) for the demonstration guide and remaining work.

## Dashboard

Run the application with `solara run app.py`. The dashboard includes:

- **Network overview:** network visualization and per-zone service levels.
- **Performance:** water loss, supply fairness, pressure distribution, and messaging charts.
- **Incidents:** boundary-link events and a leak investigation timeline.
- **Controls:** strategy, network size, demand and leak scenarios, drought, sensors, communication conditions, repair crews, seed, and simulation controls.

The dashboard defaults to a six-zone, 90-junction decentralized scenario. It has a two-day learning period for demand and pressure baselines; use the **+6 h** or **+1 day** controls to advance quickly. The interactive dashboard can run up to 2,016 ticks, while the standard experiments run for 672 ticks (seven simulated days).

![AquaNexus dashboard](media/dashboard.png)

![AquaNexus simulation recording](media/demo.gif)

The screenshots and recording are included as visual references from the earlier model version. They do not demonstrate or validate the boundary-link outage revision.

## Getting started

### Requirements

- Python 3.11 or newer
- Dependencies listed in [requirements.txt](./requirements.txt)

### Install and run

From the repository root, create and activate a virtual environment, install dependencies, and start the dashboard.

**Windows PowerShell**

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
python -m pytest -q
solara run app.py
```

**macOS / Linux**

```bash
python -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
python -m pytest -q
solara run app.py
```

The application prints a local URL when the dashboard is ready. Open that URL in a browser.

### Record a simulation

```bash
python -m watermas.record --ticks 300
```

This renders frames under `media/` and attempts to create an MP4 and GIF when `ffmpeg` is available.

## Running experiments

The standard experiment runner uses Mesa's batch-run API. Its default configuration runs 15 seeds per setting and writes CSV files to `experiments/results/`. These runs can take time; start with one experiment if you want a smaller run.

```bash
python experiments/run_experiments.py --only X-STRATEGY --seeds 15 --procs 4
python experiments/analyse.py
```

Omit `--only` to run the full experiment suite. Available experiment groups:

| Experiment | Comparison |
|---|---|
| `X-STRATEGY` | Strategies across drought severity |
| `X-SENSORS` | Sensor coverage |
| `X-FAILURE` | Sensor failure rate |
| `X-LOSS` | Message loss for centralized and decentralized strategies |
| `X-COORD` | Central coordinator failure |
| `X-CREWS` | Number of repair crews |
| `X-SCALE` | Number of zones and junctions |

To run the paired boundary-link outage comparison:

```bash
python experiments/run_resilience.py
```

This separate script compares five seeds, all three strategies, and outage/no-outage settings, then writes its data under `experiments/resilience_results/`. It records the outage window; it is not the same experiment suite as the historical seven-day results.

## Historical results

The CSVs, figures, and summary in `experiments/results/` were generated **before** the boundary-link resilience revision. They compare the original strategies; they do not measure the effect of the new outage behavior. Results below are means with 95% confidence intervals over 15 seeds, from the existing summary.

At drought severity 0.2:

| Strategy | Unmet demand (%) | Water lost (%) | Messages per tick |
|---|---:|---:|---:|
| Centralized | 2.85 ± 0.31 | 1.08 ± 0.29 | 61.55 ± 2.49 |
| Decentralized | 3.11 ± 0.32 | 0.98 ± 0.25 | 101.41 ± 2.74 |
| Local-only | 7.15 ± 0.28 | 1.18 ± 0.34 | 50.00 ± 2.47 |

These runs suggest that collaboration reduced unmet demand compared with local-only control in this setting, while decentralized coordination used more messages. Under severe drought (0.4), the decentralized strategy had higher unmet demand than the centralized baseline in the historical runs (20.43% versus 16.73%). These are model-specific results, not general claims about real water systems.

The full tables and figures are in [experiments/results/](./experiments/results/); their provenance and revision status are described in [PROVENANCE.md](./experiments/results/PROVENANCE.md).

## Limitations

- Hydraulics use a simplified zone mass balance and pressure approximation; there is no EPANET/WNTR or full pressure-flow solver.
- A boundary outage changes transfer eligibility, not the physical pipe topology or hydraulic state.
- Transfers are direct between adjacent zones; multi-hop routing is not modeled.
- Distribution planning currently uses a simulated local leak-flow estimate, a privileged percept that limits claims of full partial observability.
- Hospital priority is modeled as a weighting, not a guaranteed minimum supply.
- Message retries, crew failure, and advanced multi-round negotiation are not implemented.
- Existing historical experiments do not evaluate the resilience revision; run the paired outage script before drawing conclusions about that feature.
- This project is not validated for real infrastructure and must not be used to control operational water systems.

## Repository structure

```text
.
├── app.py                         # SolaraViz dashboard
├── watermas/
│   ├── model.py                   # Model setup, agent phases, strategies, data collection
│   ├── network.py                 # Network generation and simplified hydraulics
│   ├── messaging.py               # Message bus, inboxes, delay/loss, log
│   ├── scenarios.py               # Demand, leak, and sensor-failure processes
│   ├── metrics.py                 # Simulation metrics
│   ├── viz.py                     # Dashboard visualizations
│   ├── record.py                  # Simulation recording
│   ├── agents/                    # Sensors, detection, demand, distribution, crews
│   └── protocols/                 # Consensus, allocation, Contract Net
├── experiments/
│   ├── run_experiments.py         # Standard Mesa batch experiments
│   ├── run_resilience.py          # Paired boundary-link outage comparison
│   ├── analyse.py                 # Summary tables and figures
│   └── results/                   # Historical CSVs, figures, and provenance
├── tests/                         # Environment, agent, protocol, and metric tests
├── report/                        # Protocols, concepts, and resilience documentation
├── MODEL_SPEC.md                  # Full model specification
└── DECISIONS.md                   # Implementation assumptions and rationale
```

## Further documentation

- [MODEL_SPEC.md](./MODEL_SPEC.md) — model specification, agents, protocols, metrics, and planned experiments.
- [DECISIONS.md](./DECISIONS.md) — implementation choices, assumptions, and parameter rationale.
- [report/resilience.md](./report/resilience.md) — outage-revision scope, demonstration guide, and remaining limitations.
- [report/protocols.md](./report/protocols.md) — protocol sequence diagrams generated from message logs.
- [report/concepts-map.md](./report/concepts-map.md) — multi-agent-system concepts mapped to the implementation.
- [report/tool-justification.md](./report/tool-justification.md) — framework selection rationale.
