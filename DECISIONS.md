# DECISIONS.md

Choices made where the spec left room. Each entry says what was decided and why.

## Environment

| Item | Value |
|---|---|
| Python | 3.11.3 (Windows 11), virtual environment in `.venv/` |
| Mesa | **3.3.1** (`mesa[viz]`), with Solara 1.66.3 |
| NetworkX / NumPy / pandas / Matplotlib | 3.6.1 / 2.4.6 / 3.1.1 / 3.11.2 |

The Mesa API matches CLAUDE.md:
- `mesa.Model(seed=...)`, so `model.random` is seeded and agents get `unique_id` automatically.
- Agents are activated with `model.agents_by_type[Cls].shuffle_do(method)`. There are no schedulers.
- `mesa.batch_run(model_cls, parameters, iterations, max_steps, number_processes, data_collection_period)` runs the experiments.
- `mesa.visualization.SolaraViz(model, components, model_params, name)` builds the dashboard.

API notes:
- `batch_run` reads `datacollector.model_vars[...][step]`. The model collects once at the end of each step and does not collect in `__init__`. So row *i* is tick *i*.
- The model stops itself (`running = False`) after `max_ticks` (672).
- Mesa's own `model.rng` is not used. One NumPy generator is seeded from `model.random` (`np_rng`). Four independent sub-generators come from it, for the network, demand, leaks and sensor failures.
- The same seed gives the same network, demand and leaks under every strategy (common random numbers). This makes the strategy comparison paired and lowers variance.

## Time, units and sizing

- **Time and units.** One tick is 15 minutes and 96 ticks make a day. Flows are in L/s. Tank volumes are in "L/s·ticks", the volume 1 L/s delivers in one tick.
- **Reservoir and inlets.** One reservoir feeds every zone inlet through a trunk main. Reservoir capacity per tick is `supply_factor × (1 − drought) × total base demand`, with `supply_factor = 1.4`. Each zone has a static design share in proportion to its base demand. The inlet pipe capacity is `1.5 × supply_factor × zone base demand`.
- **Why 1.4.** It gives very little shortage at peaks with no drought (decentralised and centralised under 0.3% unmet). Local-only zones without a tank still run short at the evening peak (~2% unmet), so collaboration matters even in normal years. Drought 0.2 and 0.4 give real shortage.
- **Tanks.** There is one tank per 2–3 zones, `round(num_zones / 2.5)` in total. Each is attached to the far edge of one zone and holds 4 hours of the demand of 2.5 zones. Tanks fill from unused allocation and drain when the zone is short, down to a reserve chosen by the Distribution Agent.
- **Demand profiles.** There are three zone types: residential (two peaks, at 07:15 and 19:30), commercial (daytime) and mixed. Weekends (days 5–6) shift the peaks about 1.5 h later and lower the morning peak. Each profile is normalised to a weekday mean of 1. The residential peak is 1.78× the mean.
- **Demand noise.** Zone-level AR(1) noise (4%) is multiplied by junction-level log-normal noise (5%).

## Hydraulics (MODEL_SPEC §4)

**Zone mass balance.**
- Zone supply = inlet allocation + transfers in − transfers out + tank drain.
- Leak loss is taken first.
- Delivered = min(demand, available − leak).

**Sharing under shortage.** Junction service ratios are `r_j = min(1, λ·w_j)` with `w_j = 1/(1 + 0.25·hops_from_inlet)`. `λ` is solved by bisection so the zone total matches. Far junctions are therefore served last, but no junction is cut off completely.

**Pressure.** `p_j = setting_z × r_j × (50 − Δelev_j − 10·m_z²·hops_j/hops_max) − leak_drop_j`, clipped to [0, 100].
- `m_z` is the zone demand multiplier and `Δelev` is the elevation relative to the zone inlet (−9 … +12 m).
- The `10·m²` term is the head loss to the far end of the zone. Without it pressure would not depend on time of day.
- `setting_z` (0.8–1.2) is the inlet pressure-control valve decided by the Distribution Agent.
- At nominal demand and setting 1, every junction is within 15–60 m (this is test T2).

**Leaks.**
- Outflow is pressure dependent: `rate × sqrt(local head / 40 m)`. This is why pressure management (lowering the setting) saves water.
- Leak drop is `min(30, 2.5 × leak flow)` metres at the pipe ends, halved per hop and ignored beyond 5 hops.
- A main's leak counts half to each end zone.
- Leak rates grow by 0.1% per tick until repaired.

**Leak arrivals.** Leaks are Poisson at `leak_rate_per_day` and start after the warm-up period.
- Severities are 60% small (0.6–2 L/s), 32% medium (2–4.5) and 8% large (4.5–9).
- `many-small` uses 4× the rate with 0.4–1.5 L/s leaks.
- `burst-main` adds one 12–18 L/s leak on a random inter-zone main one day after warm-up, plus the random background.

**Sensor failure.** Each sensor is a two-state Markov chain. `sensor_failure_rate` is the long-run fraction of time it is failed, and a failure lasts 48 ticks (12 h) on average. A per-tick probability would make 0.3 meaningless.

## Agents

**Warm-up: two days (`warmup_ticks = 192`).** On day 0 the detector learns its time-of-day pressure baseline. On day 1 it learns the residual noise per hour. Leaks start after warm-up, so a 7-day run has 5 days of leak exposure.

**Leak Detection Agent (the most tuned part).** Each tick:
1. **Expectation.** Expected pressure is a moving average per 15-minute slot, kept separately for weekdays and weekends and normalised by the valve setting. The weekend falls back to the weekday baseline until it has been learned.
2. **Common mode.** The zone's readings are fitted to `α·expected + β·hops` (plus `γ·expected·hops` with 7+ sensors, or scale-only with fewer than 3). Under uniform service the hydraulics give exactly this form, so drought, valve changes and demand that differs from the learned day all cancel out.
3. **Subspace matched filter (GLRT).** For every pipe, the leak signature `0.5^hops` is projected through the same fit. An earlier plain residual detector missed a 3.4 L/s leak right on a sensor in a 4-sensor zone, because the fit absorbed the leak. The projection fixes that.
4. **Noise and thresholds.** Residuals are whitened by a noise level learned per sensor and hour. This is the "adapt thresholds to noise" requirement. It also makes the detector less trigger-happy at peaks, where the baseline predicts less well.
5. **Belief update.** Each pipe's log-odds are updated with the Gaussian LLR of the statistic (assumed effect 3σ). This is a CUSUM: clipped to [0, 9] and at most +1 per tick. So confirming at P > 0.85 needs about 6 ticks (1.5 h) of consistent evidence.
6. **Choosing the parameters.** The effect size and per-tick cap were picked from a sweep of (2.5, 1.5), (3, 1.5), (3, 1) and (3.5, 1.5) over 6 seeds × 3 strategies × 2 drought levels. (3, 1) gave the fewest false alarms with similar misses. With 2.5 and 2.5 there were 12–29 false confirmations per run.
7. **Confirmation and ownership.** At most one new confirmation per zone per tick (two for the coordinator), never within 2 pipes of an open task. Each main is managed by its lower-numbered zone, so a leak never gets two tasks.

**Confidence weighting.** Evidence is multiplied by a weight `w`. Each false alarm reported with `failure` multiplies `w` by 0.85 (floor 0.4). Each successful repair adds 0.05 (cap 1). After either outcome the beliefs within 2 pipes are reset.

**Consensus (§6.1).** Each pair of zones runs consensus on the shared main's **per-tick log-likelihood increment**, and each keeps its own fused sum: `Λ ← clip(Λ + 2·x̄, 0, cap)`. The pair's total evidence is twice the average.
- The first version ran consensus on each zone's cumulative (zero-clipped) log-odds. That doubled the false alarms on mains (13 against 2 for centralised over 4 seeds), because adding two non-negative noise processes biases upwards.
- Zones also run consensus on the boundary pressure of each shared main (used in the allocation cost) and on the network-wide mean pressure.
- The network-wide mean uses the Metropolis weight `min(ε, 1/(1+max(d_i, d_j)))`, because `ε = 0.3` diverges for zone degree ≥ 4.
- There are 3 rounds per tick. Estimates restart from local values each tick. A lost message means the stale received value is used.

**Distribution Agent (BDI-lite).**
- Beliefs: forecast, pressure range, tank, leak estimate and allocation.
- Leak estimate: the zone's inlet meter minus its customer meters (a district-metered-area water balance, which is local information).
- Tank reserve: 15% if the 2-hour forecast exceeds supply, otherwise 50%.
- Valve setting: −0.03 if pressure is high, +0.03 if pressure is low, −0.02 if the minimum pressure is above 30 m (pressure management to cut leakage).
- The setting is sent to the zone's detector (or the coordinator) only when it changes.

**Negotiation (§6.2).**
- FIPA `refuse` is not in the spec's performative list, so donors with no surplus decline with `reject-proposal`.
- Tank water counts as surplus only when the tank is more than 60% full, so neighbours cannot empty it before the peak.
- Requesters rank offers by cost = 1 + utilisation of the main + a low-boundary-pressure penalty (from consensus).

**Centralised baseline.**
- The coordinator allocates the reservoir with water-filling at an equal, priority-weighted service ratio, then tops up tanks.
- Where a zone's inlet capacity binds, it orders a transfer from a neighbour with spare inlet capacity.
- It assigns repairs to the nearest free crew, using crew status messages.
- After `coordinator_failure_tick` it discards its inbox and sends nothing. Zones fall back to the static share after 4 ticks without an allocation. In the centralised design zones do no leak detection of their own, which is the single point of failure being demonstrated.

**Local-only.** Zones use their static share and own tank only. Each zone has a fixed crew (`zone mod num_crews`) and sends it repair `request`s directly (crews belong to no zone). There are no inter-zone messages (test T13).

**Crews.**
- A crew bids only if it has at most one job. Its estimated completion = remaining work + travel (hops / `crew_speed`, default 3 hops per tick) + `repair_time` (default 8 ticks = 2 h).
- On arrival it searches within 1 pipe of the reported pipe. If it finds a leak it repairs it and reports `inform` repair-done; if not, it reports `failure`.

## Metrics

- **Leak timings.** Mean time to detect and to repair are **censored means**: undetected leaks count with their age so far. This keeps every tick NaN-free (test T15) and penalises missed leaks instead of hiding them.
- **True and false positives.** A confirmation is a true positive if an active leak is within 1 pipe and that leak was not already confirmed. If no active leak is nearby it is a false positive. Repeat confirmations of the same leak count as neither.
- **Water lost %** = leak loss ÷ (delivered + leak loss), accumulated over the run.
- **Gini** is computed over junction service ratios each tick; `gini_mean` is the run average.

## Experiments and deviations

- **Experiment base settings.** `leak_rate_per_day = 2.0` (the spec default of 0.5 gives only about 2 leaks in the 5 exposed days, too few to measure) and `drought_severity = 0.2` unless the experiment varies it. There are 15 seeds per setting, the same seeds in every setting, so comparisons are paired. A run is 672 ticks, of which the first 192 are the learning period without leaks.
- **Minimum zone size.** The generator accepts at least 6 junctions per zone (not 8), because X-SCALE asks for 8 zones with 60 junctions.
- **Confidence intervals.** 95% t-intervals, using a closed-form t approximation (no SciPy dependency).
- **Dashboard.** `max_ticks` is 2016 (3 weeks) so the demo can run past the experiment horizon. The "+6 h" and "+1 day" buttons fast-forward through the learning period. The screenshots in `media/` come from headless Chrome driven through the DevTools protocol, not from the user's browser.
- **No message retries.** A lost repair `request` (centralised, local-only) or a lost `cfp` or `accept-proposal` is not retransmitted, except that a Contract Net call with no bids is re-announced. This is why repair time grows quickly with message loss in X-LOSS. Retries would be the obvious next step.
- **Crew count has little effect (X-CREWS).** At about 10 leaks per run and a 2-hour repair, crews rarely compete. The effect would appear at higher leak rates (the `many-small` scenario).
