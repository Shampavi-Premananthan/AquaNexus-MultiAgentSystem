# AquaNexus: Self-Organizing Multi-Agent System for Resilient Water Distribution During Network Disruptions

CM3630 Multi-Agent Systems, University of Moratuwa. Mesa 3.3 + NetworkX + SolaraViz.

**Research question:** How can autonomous distribution zones reorganize local water-sharing agreements during network disruptions, and how does this compare with centralized and local-only control under the same conditions?

**Why MAS?** Local demand, reserves and observations differ between zones. When a boundary link becomes unavailable, agents independently revise their eligible partners and negotiate feasible transfers rather than receiving a complete replacement allocation from a central planner. This is a hypothesis to evaluate, not a claim that MAS always outperforms conventional control.

**Revision:** A configurable boundary-link closure and recovery is implemented. The physical network remains fixed; only eligible transfer relationships change. See `report/resilience.md` for demonstration, evaluation and limitations. The media below are from the original version.

![Dashboard](media/dashboard.png)

![Demo](media/demo.gif)

(`media/demo.mp4` is the same recording.)

## The system

A generated network of 60–120 junctions in 4–8 zones (one reservoir, one tank per 2–3 zones, inter-zone mains with
boundary valves). One tick = 15 minutes. Simplified hydraulics: zone mass balance, service shared by hop distance,
pressure from head loss, elevation and leak drop, pressure-dependent leakage.

| Agent | Architecture | Role |
|---|---|---|
| Sensor | reactive | noisy pressure/flow readings to its zone's detector; silent when failed |
| Leak Detection (per zone) | deliberative, beliefs | learns expected pressure, Bayesian P(leak) per pipe, consensus on shared mains, starts repairs |
| Demand (per zone) | adaptive | learns the daily profile, forecasts 2 h ahead |
| Distribution (per zone) | BDI-lite | valve settings, tank reserve, water negotiation |
| Maintenance (shared crews) | task-driven | bids by completion time, travels, repairs |
| Coordination (one) | central | **baseline only**: pooled detection, proportional-fair allocation, nearest-crew repairs |

Strategies: `centralised`, `decentralised` (consensus + negotiation + Contract Net), `local-only` (no communication).
All cross-zone information travels as FIPA-style messages through a `MessageBus` with delay, loss and a log
(`report/protocols.md` has sequence diagrams built from a real log). See `DECISIONS.md` for every modelling choice
and `report/concepts-map.md` for lecture concepts → code.

## Run

```bash
python -m venv .venv
.\.venv\Scripts\Activate.ps1          # macOS/Linux: source .venv/bin/activate
pip install -r requirements.txt
pytest -q                             # original and new regression tests
solara run app.py                     # dashboard (use "+1 day" to skip the 2-day learning period)
python -m watermas.record --ticks 300 # frames, media/demo.mp4, media/demo.gif (needs ffmpeg)
python experiments/run_experiments.py && python experiments/analyse.py
python experiments/make_protocol_diagrams.py
```

## Historical results (before resilience revision; 15 seeds × 7 days per setting, mean ± 95% CI; full tables in `experiments/results/summary.md`)

Figures: `experiments/results/X-*.png`. Base case: drought 0.2, 2 leaks/day, 40% sensor coverage, 2 crews.

| Experiment | Finding |
|---|---|
| **X-STRATEGY** | Leak handling is equivalent for centralised and decentralised (water lost 1.08 ± 0.29 vs 0.98 ± 0.25 %; time to repair 14.6 vs 13.7 h; differences within the CIs). Collaboration matters for water sharing: at drought 0 local-only leaves 2.16 % of demand unmet against 0.2–0.3 %, and at drought 0.2 it leaves 7.2 % against 2.9 / 3.1 %. **Under severe drought (0.4) the decentralised negotiation is worse than the central allocator: 20.4 vs 16.7 % unmet**, and close to local-only (21.0 %). Its price is communication: about 1.6× the messages per tick (101 vs 62 at drought 0.2). |
| **X-SENSORS** | Coverage is the strongest lever on detection: mean time to detect falls from about 30 h (20 % coverage) to 3 h (80 %) for every strategy. Water lost falls from 2.3–2.8 % to about 0.5 %. Decentralised and centralised are within CIs of each other. |
| **X-FAILURE** | Failing sensors raise detection time and false alarms for all strategies. False confirmations at 30 % failure: 12.5 ± 2.1 decentralised, 7.8 ± 1.5 centralised, 16.0 ± 2.0 local-only. Pooled data (centralised) helps most; consensus on shared mains helps less than pooling. |
| **X-LOSS** | Both degrade. At 40 % loss time to repair rises from about 14 h to 43 h (centralised) and 42 h (decentralised). Unmet demand rises from 2.9 to 4.7 % (centralised) and from 3.1 to 7.1 % (decentralised): negotiation needs several rounds of messages and is hurt more. There are no message retries (see `DECISIONS.md`). |
| **X-COORD** | The single point of failure is clear. If the coordinator fails at tick 300, time to detect rises from 12 h to 41 h, missed leaks from 1.5 to 6.7 per run, and water lost from 1.1 to 4.3 %. Decentralised, with no coordinator, is unaffected (water lost 1.0 %). |
| **X-CREWS** | **No measurable effect** of crew count (1–6) with about 10 leaks per run: crews rarely compete. This would need a higher leak rate or the `many-small` scenario to show. |
| **X-SCALE** | Messages per tick grow roughly linearly with network size, and decentralised stays at about 1.5–1.7× centralised (61 → 139 for 6 → 8 zones/120 junctions). Leak and shortage metrics improve with more junctions per zone (more sensors) and do not degrade with the number of zones. |

**Summary.** Decentralised coordination matches the central coordinator for leak detection and repair, removes the
single point of failure, and keeps working when the coordinator fails. It does not match the central allocator for
sharing water under severe drought, is more sensitive to message loss and to false alarms from failing sensors, and
costs about 60 % more messages.

### Limitations

- Leaks are 1–2 % of supplied water in these runs, so water-lost differences between strategies are small. The CIs are wide because only about 10 leaks occur per run.
- False confirmations (about 4 per run) are not negligible. They cost crew time, not water.
- Hydraulics are simplified by design (no pressure-flow solver). Results are about coordination, not about real networks.
- No message retransmission, no crew failure and no learning of negotiation behaviour.
- The dashboard screenshots were taken with headless Chrome; check the layout in your own browser.

## Project layout

See `CLAUDE.md` §2. Code is in `watermas/`, tests in `tests/`, experiments in `experiments/`, report material in `report/`.
