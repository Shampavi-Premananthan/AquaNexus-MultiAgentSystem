# Lecture concept → where it appears

| Concept | Where in the model | Evidence |
|---|---|---|
| **Autonomy** | Each Distribution Agent chooses its own valve setting, tank reserve and which offers to accept; each Leak Detection Agent decides when to suspect/confirm a leak. | `agents/distribution.py` (`_throttle`, `plan`, `decide`), `agents/leak_detection.py` (`manage`) |
| **Reactivity** | Sensors react to pressure each tick. A Distribution Agent lowers the head setting when pressure is high and raises it when low. | `agents/sensor.py`, `DistributionAgent._throttle` |
| **Pro-activeness** | A zone requests water *before* a shortage, from the 2-hour demand forecast, and drops its tank reserve ahead of a forecast peak. | `DistributionAgent.plan` (`peak_ahead`, `deficit`) |
| **Social ability** | All cross-zone information is a FIPA-style message through the `MessageBus`. | `messaging.py`, `report/protocols.md` |
| **Reactive architecture** | Sensor Agent: sense → send, no state. | `agents/sensor.py` |
| **Deliberative architecture (beliefs)** | Leak Detection Agent holds P(leak) per pipe, updated with a Bayesian log-odds rule, and acts on thresholds 0.6 / 0.85. | `LeakBeliefModel`, `LeakDetectionAgent.probabilities` |
| **BDI-lite** | Distribution Agent: *beliefs* (forecast, pressure, tank, allocation), *desire* (meet demand within limits), *intention* (valve plan: setting, reserve, transfers). | `DistributionAgent.beliefs / desire / intention` |
| **Task-driven architecture** | Maintenance Agent: queue of jobs, travel → inspect → repair → report. | `agents/maintenance.py` |
| **Environment properties** | *Partially observable* (sensors on ~40% of junctions, noise, failures); *stochastic* (demand noise, Poisson leaks); *dynamic* (daily profile, leak growth); *networked* (graph hydraulics). | `network.py`, `scenarios.py` |
| **Communication (FIPA ACL)** | `inform, request, propose, accept-proposal, reject-proposal, cfp, failure, cancel`; per-agent inboxes, delay, loss, log, per-performative counters. | `messaging.py`, tests T5 |
| **Coordination: centralised / decentralised / none** | `strategy` = `centralised` (Coordination Agent), `decentralised` (consensus + negotiation + Contract Net), `local-only`. | `model.py`, `agents/coordination.py`, experiments X-STRATEGY, X-LOSS, X-COORD |
| **Distributed consensus** | Average consensus between zones on shared-main leak evidence, boundary pressure and network mean pressure; stale values under message loss; Metropolis weights for convergence. | `protocols/consensus.py`, `LeakDetectionAgent.consensus_round`, test T9, metric `consensus_error` |
| **Negotiation / cooperative resource allocation** | Request → propose → accept/reject with a proportional fairness rule (`deficit × priority`) and cost-ordered acceptance. | `protocols/allocation.py`, `DistributionAgent.respond/decide`, test T10 |
| **Task allocation (Contract Net)** | cfp → propose (ETA) → award lowest → reject others → inform/failure; re-announce when no bids. | `protocols/contract_net.py`, `LeakDetectionAgent._announce/_resolve_calls`, test T11 |
| **Emergence** | Starved downstream zones and cascades: one leak lowers pressure in several zones; far junctions are served last in shortage (fairness Gini rises at demand peaks). | Dashboard Gini chart; hydraulics in `network.py` |
| **Robustness** | Performance under sensor failure, message loss, sensor coverage, crew limits, and coordinator failure. | Experiments X-FAILURE, X-LOSS, X-SENSORS, X-CREWS, X-COORD |
| **Adaptation** | Demand Agents learn the daily profile per slot (weekday/weekend); Leak Detection Agents learn expected pressure per slot and noise per sensor per hour (adaptive threshold); confidence weight drops after false alarms. | `DemandAgent.learn`, `LeakBeliefModel.update`, test T11 |
| **Single point of failure** | `coordinator_failure_tick` silences the Coordination Agent; zones fall back to static shares and have no local detection. | test T8, experiment X-COORD |

## Resilience revision

Situatedness: incident boundary-valve availability is a local environmental percept. Self-organization: eligible trading partners change during closure and recovery, and transfer agreements are negotiated again without a global allocation plan in decentralized mode. Emergence: network-wide patterns of negotiated transfers are observable; improvement must be measured, not assumed. Physical topology is fixed and direct transfers only are supported.
