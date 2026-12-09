# Resilience revision and viva guide

## Problem
Leak detection alone can be handled by conventional algorithms. The MAS research problem is adaptive resource-sharing among autonomous zones with local demand, reserves and different priorities when a transfer link becomes unavailable. Compare decentralized negotiation with centralized control and independent local agents. A centralized resilient controller may outperform MAS; the original single-coordinator comparison is not proof of universal superiority.

## Implemented changes
- Configurable temporary boundary-valve outage and reopening; deterministic selection prefers a non-bridge edge.
- Both centralized and decentralized strategies respect closed transfer links; the environment filters previously committed transfers before execution.
- Distribution agents refresh eligible neighbors each planning phase, filter requests/offers on unavailable links, and negotiate again using the original protocol.
- Dashboard shows closed links in red dashed lines, closure count and event count.
- Regression tests and a separate paired experimental script are supplied.

## Viva demonstration
Run the dashboard, use decentralized strategy and drought 0.2. Advance to tick 240, observe the closed boundary link, requests and proposals on surviving links, then advance beyond tick 288. Compare the same seed with outage disabled and with centralized and local-only strategies. Do not claim that alternative transfers always occur: this depends on available surplus and demand. Show message logs and actual transfer arrows as evidence. Run `python experiments/run_resilience.py` for five paired seeds and three strategies, with and without the outage. The script records demand, delivered water, critical demand, critical delivery, messages and active links during the outage window. No new numerical results are supplied because execution was blocked.

## Lecture alignment
Dynamic: demand and link status change. Interconnected: transfers affect donor and recipient. Distributed: zone agents decide independently. Uncertainty: noisy/missing measurements and message loss. Situatedness: local boundary availability. Autonomy: local allocation decisions. Adaptivity: renewed partner eligibility and learned demand. Sociability: FIPA-style request/propose/accept. Self-organization: revised direct trading relationships; emergence: collective allocation patterns, to be demonstrated rather than assumed.

## Remaining limitations
This is a simplified boundary-transfer outage, not full hydraulic isolation, pipe-rupture propagation or multi-hop routing. Leak detection communication remains separate from physical transfer links. Existing distribution planning still uses simulated true local leak flow, a privileged percept; replace with a calibrated measurement-based estimate before claiming fully partial observability. Hospital priority remains a weight, not a guaranteed minimum; multi-round counteroffers, message retries, agent failure/rejoin and improved crew contention are not implemented in this revision. Historical results and media are unchanged. The original and revised tests need runtime verification in an environment with Mesa and Solara installed. Do not deploy to real water infrastructure.
