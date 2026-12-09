# Tool choice: NetLogo vs JADE vs Mesa

| Criterion | NetLogo | JADE | **Mesa 3 (chosen)** |
|---|---|---|---|
| Language / ecosystem | NetLogo DSL, limited libraries | Java, FIPA-compliant platform | Python: NetworkX, NumPy, pandas, Matplotlib |
| Agent communication | Hand-built (no ACL) | **Native FIPA ACL**, directory facilitator, real distribution | Hand-built; here a small `MessageBus` with FIPA performatives, delay, loss, log |
| Network / graph models | `nw` extension, basic | Not provided | NetworkX graphs, shortest paths, generators |
| Numerical work (Bayesian update, least squares, hydraulics) | Awkward, slow | Java code, manual | NumPy: vectorised, a 7-day run takes ~2 s |
| Visualisation | Built-in, quick, less customisable | None built in | SolaraViz + custom Matplotlib component (dark, flow-scaled pipes, pulsing leaks) |
| Experiments | BehaviorSpace (good) | Manual | `mesa.batch_run` + pandas → mean and 95% CI figures |
| Reproducibility | Seeds supported | Real threads make runs non-deterministic | One seed controls everything; test T6 checks identical runs |
| Install on slow internet | Single download | JDK, JADE jars | `pip install mesa[viz]` |
| Learning curve for this brief | Low | High | Low–medium |

## Why Mesa

1. **The model is numerical and graph-based.** The detector is a Bayesian filter with projected least squares and the hydraulics are a mass balance on a graph. NumPy and NetworkX make these short and testable. In NetLogo or JADE they would be much longer.
2. **Reproducible experiments matter more than a real network.** The research question compares three strategies under noise, sensor failure and message loss over many seeds. This needs deterministic, fast, batch-runnable simulation. JADE's strength is real distributed deployment, but its threads and wall-clock timing make a paired, seeded comparison hard.
3. **Explicit messages are still possible.** JADE gives FIPA ACL for free, but the assignment needs the *logic* of the protocols and message counts, not interoperability. A 200-line `MessageBus` provides FIPA-style performatives, per-agent inboxes, delay, loss, a log, and CSV export for the sequence diagrams.
4. **Dashboard.** SolaraViz gives sliders, Play/Step/Reset and a model lifecycle. The network view is a custom Matplotlib figure, which gives full control over the style.
5. **Trade-off accepted.** Mesa has no built-in ACL or agent platform, and the hydraulics are simplified (no EPANET/WNTR, by the brief). Agents never read global state; every cross-zone fact travels as a message.
