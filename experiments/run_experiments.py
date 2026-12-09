"""Run every experiment of MODEL_SPEC.md section 8 with mesa.batch_run.

usage: python experiments/run_experiments.py [--seeds 15] [--procs 4] [--only X-LOSS ...]
Each run is 7 simulated days (672 ticks). The same seeds are used for every setting (paired design).
"""
from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path

import mesa
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from watermas.model import WaterNetworkModel  # noqa: E402

RESULTS = Path(__file__).parent / "results"
BASE = {"leak_rate_per_day": 2.0, "drought_severity": 0.2, "log_messages": False, "max_ticks": 672}
STRATS = ["centralised", "decentralised", "local-only"]
KEEP = ["water_lost_pct", "nrw_pct", "gini_mean", "min_zone_ratio_mean", "pressure_compliance_pct", "unmet_pct",
        "critical_unmet_pct", "true_positives", "false_positives", "missed_leaks", "leaks_total", "leaks_repaired",
        "mean_time_to_detect_h", "mean_time_to_repair_h", "messages_per_tick", "messages_per_resolved_leak",
        "inter_zone_messages", "messages_dropped"]

EXPERIMENTS: dict[str, list[dict]] = {
    "X-STRATEGY": [{"strategy": STRATS, "drought_severity": [0.0, 0.2, 0.4]}],
    "X-SENSORS": [{"strategy": STRATS, "sensor_coverage": [0.2, 0.4, 0.6, 0.8]}],
    "X-FAILURE": [{"strategy": STRATS, "sensor_failure_rate": [0.0, 0.1, 0.2, 0.3]}],
    "X-LOSS": [{"strategy": ["centralised", "decentralised"], "message_loss": [0.0, 0.1, 0.2, 0.3, 0.4]}],
    "X-COORD": [{"strategy": ["centralised"], "coordinator_failure_tick": [0, 300]},
                {"strategy": ["decentralised"], "coordinator_failure_tick": [0]}],
    "X-CREWS": [{"strategy": STRATS, "num_crews": [1, 2, 4, 6]}],
    "X-SCALE": [{"strategy": ["centralised", "decentralised"], "num_zones": [4, 6, 8],
                 "num_junctions": [60, 90, 120]}],
}


def run(name: str, seeds: int, procs: int) -> pd.DataFrame:
    rows = []
    for grid in EXPERIMENTS[name]:
        params = {**BASE, **grid, "seed": list(range(seeds))}
        rows += mesa.batch_run(WaterNetworkModel, params, iterations=1, max_steps=672, number_processes=procs,
                               data_collection_period=-1, display_progress=False)
    df = pd.DataFrame(rows)
    cols = [c for c in df.columns if c in KEEP or c in {k for g in EXPERIMENTS[name] for k in g} | {"seed"}]
    df = df[cols].drop_duplicates(subset=[c for c in cols if c not in KEEP]).reset_index(drop=True)
    return df


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--seeds", type=int, default=15)
    ap.add_argument("--procs", type=int, default=4)
    ap.add_argument("--only", nargs="*", default=list(EXPERIMENTS))
    args = ap.parse_args()
    RESULTS.mkdir(exist_ok=True)
    for name in args.only:
        t0 = time.time()
        df = run(name, args.seeds, args.procs)
        df.to_csv(RESULTS / f"{name}.csv", index=False)
        print(f"{name}: {len(df)} runs in {time.time() - t0:.0f}s", flush=True)


if __name__ == "__main__":
    main()
