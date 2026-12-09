# CLAUDE.md: Self-Organizing Multi-Agent System for Resilient Water Distribution During Network Disruptions

University assignment for CM3630 Multi-Agent Systems (University of Moratuwa). Original development instructions retained below for provenance; see report/resilience.md for the revision and remaining work.
The full model spec is in `MODEL_SPEC.md`. Read it fully before writing code.

Work through the phases in §4 in order. Keep a todo list, run the tests at the end of every phase, and fix failures
before moving on. Do not stop to ask questions unless something is genuinely blocking; make the sensible choice,
record it in `DECISIONS.md`, and continue.

---

## 1. Hard constraints

- **Framework: Mesa 3.x** (Python agent-based modelling) with **NetworkX** for the pipe network and Mesa's
  **SolaraViz** for the browser dashboard. Check the installed Mesa version first and use its current API:
  agents get unique ids automatically, `model.agents` is an `AgentSet`, activation uses
  `model.agents.shuffle_do("step")` or `AgentSet.do(...)` rather than the removed schedulers, and
  `mesa.batch_run` runs experiments. If the API differs from this, follow the installed version and note it in `DECISIONS.md`.
- **Python 3.11+**. `requirements.txt` contains only: `mesa[viz]`, `networkx`, `numpy`, `pandas`, `matplotlib`,
  `pytest`. Slow internet: no other packages (no WNTR, no EPANET, no torch).
- **Agents are autonomous and decentralised.** Each zone owns its own agents and decides from local information
  and messages from neighbours. The central Coordination Agent exists only as the **baseline** strategy that the
  decentralised strategies are compared against. Do not let agents read global state they could not observe;
  all cross-zone information travels as messages.
- **Messages are explicit.** Implement a small `MessageBus` (§3 of MODEL_SPEC.md) with FIPA-style performatives,
  per-agent inboxes, delivery delay and loss probability, and a message log. Count every message.
- **Reproducible**: one seed controls everything (`model.random` and a NumPy generator seeded from it).
- **Simplified hydraulics** as specified in MODEL_SPEC.md §4. Do not attempt full pressure-flow solving.
- Type hints, small functions, docstrings on public classes. No commented-out code.

---

## 2. Project layout

```
water-mas/
├── CLAUDE.md
├── MODEL_SPEC.md
├── DECISIONS.md                 # you create
├── README.md                    # you create: overview, screenshots/GIF, how to run, results summary
├── requirements.txt
├── watermas/
│   ├── __init__.py
│   ├── model.py                 # WaterNetworkModel: setup, step, strategies, data collection
│   ├── network.py               # network generation, zones, hydraulics
│   ├── messaging.py             # MessageBus, Message, performatives, log export
│   ├── agents/
│   │   ├── sensor.py
│   │   ├── leak_detection.py
│   │   ├── demand.py
│   │   ├── distribution.py
│   │   ├── maintenance.py
│   │   └── coordination.py
│   ├── protocols/
│   │   ├── consensus.py         # average consensus for leak and pressure estimates
│   │   ├── allocation.py        # negotiated water sharing between zones
│   │   └── contract_net.py      # repair task allocation to maintenance crews
│   ├── scenarios.py             # leak scenarios, demand profiles, drought
│   └── metrics.py
├── app.py                       # SolaraViz dashboard (run with: solara run app.py)
├── experiments/
│   ├── run_experiments.py       # mesa.batch_run for every experiment in MODEL_SPEC.md §8
│   ├── analyse.py               # figures with mean and 95% CI
│   └── results/                 # CSVs and PNGs
├── tests/
│   └── test_*.py                # MODEL_SPEC.md §9
├── media/                       # screenshots and demo GIF
└── report/
    ├── concepts-map.md          # lecture concept → where it appears
    ├── protocols.md             # mermaid sequence diagrams of every protocol, built from real message logs
    └── tool-justification.md    # NetLogo vs JADE vs Mesa comparison and why Mesa was chosen
```

---

## 3. Dashboard: modern and engaging (`app.py`)

The dashboard is what the examiner sees first. It must look polished and make the agents' behaviour visible.

**Layout** (SolaraViz, wide screen):
- Left sidebar: scenario controls (strategy, number of zones, leak rate, drought severity, sensor noise,
  sensor failure rate, message loss, message delay, number of repair crews, seed), plus Play / Step / Reset.
- Centre: the **network view**, large, drawn with matplotlib (custom component) on a dark background.
- Right: big KPI cards (Water lost %, Supply fairness (Gini), Mean leak response time, Unmet demand %,
  Messages per tick), then line charts below.

**Network view styling:**
| Element | Style |
|---|---|
| Background | `#11161d` |
| Zones | soft translucent convex-hull fills, one muted colour per zone, zone name label |
| Pipes | width ∝ flow, colour by flow (grey-blue → bright cyan) |
| Junctions | colour by pressure (red low → green normal → amber high), size by demand |
| Reservoir and tanks | larger square markers, fill level shown as a bar |
| Active leak (true) | pulsing red ring (radius oscillates with the tick) |
| Suspected leak (agents' belief) | dashed amber ring, label with confidence %, e.g. `"leak? 72%"` |
| Confirmed and assigned | crew icon (triangle) travelling along pipes to the site |
| Messages (toggle) | thin animated arcs between zone controllers, coloured by performative |
| Text | `#c8cdd7`, clean sans-serif |

Show a small legend and a title strip: "Water Network: <strategy> · tick <n>".

**Charts** (same palette): water lost over time, Gini of supply ratio over time, pressure distribution histogram,
leak timeline (true leak start, first suspicion, confirmation, repair, per leak, as a Gantt-style chart),
messages per tick by performative.

**Demo recording**: `python -m watermas.record --ticks 300` renders the network view each tick to
`media/frames/` and, if ffmpeg is installed, combines them into `media/demo.mp4` and `media/demo.gif`.

---

## 4. Phases

| Phase | Work | Done when |
|---|---|---|
| 0 | venv, install, check Mesa version and API; `DECISIONS.md` §Environment | Smoke test passes |
| 1 | Network generation, zones, simplified hydraulics, demand profiles, leaks | T1–T4 pass |
| 2 | MessageBus with delay, loss and log | T5–T6 pass |
| 3 | Agents and the centralised baseline | T7–T8 pass |
| 4 | Decentralised protocols: consensus, negotiated allocation, Contract Net repairs | T9–T13 pass |
| 5 | Metrics and data collection | T14–T15 pass |
| 6 | Dashboard (§3) | `solara run app.py` shows the dashboard with no console errors; screenshots in `media/` |
| 7 | Experiments and figures | `experiments/results/` filled with CSVs and PNGs |
| 8 | README, `report/` files, demo GIF | Definition of done met |

The dashboard runs in the browser, but you cannot see it. After phase 6, ask the user for a screenshot and adjust
the visuals from their feedback.

---

## 5. Run commands

```bash
python -m venv .venv
# Windows: .\.venv\Scripts\Activate.ps1   macOS/Linux: source .venv/bin/activate
pip install -r requirements.txt
pytest -q
solara run app.py
python experiments/run_experiments.py && python experiments/analyse.py
```

---

## 6. Definition of done

- `pytest -q` passes.
- The dashboard runs all three strategies and looks as specified in §3.
- Every experiment in MODEL_SPEC.md §8 has a CSV and a figure.
- `README.md`, `DECISIONS.md` and the three `report/` files are complete enough to paste into the assignment report.
