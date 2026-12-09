"""Figures (mean and 95% CI bands) and summary tables for every experiment in experiments/results/.

usage: python experiments/analyse.py
Outputs one PNG per experiment, plus summary.csv and summary.md.
"""
from __future__ import annotations

from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402

RESULTS = Path(__file__).parent / "results"
COLOURS = {"centralised": "#c47f17", "decentralised": "#0e7490", "local-only": "#b4233c"}
LABELS = {
    "water_lost_pct": "Water lost (%)", "unmet_pct": "Unmet demand (%)", "gini_mean": "Mean Gini of service ratio",
    "mean_time_to_detect_h": "Mean time to detect (h)", "mean_time_to_repair_h": "Mean time to repair (h)",
    "pressure_compliance_pct": "Pressure compliance (%)", "false_positives": "False confirmations per run",
    "messages_per_tick": "Messages per tick", "missed_leaks": "Missed leaks per run",
    "critical_unmet_pct": "Critical-user unmet demand (%)",
}
PLAN = {
    "X-STRATEGY": ("drought_severity", "Drought severity", ["water_lost_pct", "unmet_pct", "gini_mean", "mean_time_to_repair_h"]),
    "X-SENSORS": ("sensor_coverage", "Sensor coverage", ["mean_time_to_detect_h", "false_positives", "missed_leaks", "water_lost_pct"]),
    "X-FAILURE": ("sensor_failure_rate", "Sensor failure rate", ["mean_time_to_detect_h", "false_positives", "missed_leaks", "water_lost_pct"]),
    "X-LOSS": ("message_loss", "Message loss probability", ["mean_time_to_repair_h", "unmet_pct", "gini_mean", "messages_per_tick"]),
    "X-CREWS": ("num_crews", "Repair crews", ["mean_time_to_repair_h", "water_lost_pct", "missed_leaks", "messages_per_tick"]),
}


def t_crit(df: int) -> float:
    """Two-sided 95% Student-t critical value (Cornish-Fisher approximation, good for df >= 3)."""
    z = 1.959964
    return z + (z ** 3 + z) / (4 * df) + (5 * z ** 5 + 16 * z ** 3 + 3 * z) / (96 * df ** 2)


def mean_ci(values: pd.Series) -> tuple[float, float]:
    n = len(values)
    if n < 2:
        return float(values.mean()), 0.0
    return float(values.mean()), t_crit(n - 1) * float(values.std(ddof=1)) / np.sqrt(n)


def style(ax) -> None:
    ax.grid(color="#e3e6eb", lw=0.7)
    for side in ("top", "right"):
        ax.spines[side].set_visible(False)


def lines(df: pd.DataFrame, x: str, xlabel: str, metrics: list[str], title: str, out: Path) -> None:
    fig, axes = plt.subplots(2, 2, figsize=(10, 7))
    for ax, metric in zip(axes.ravel(), metrics):
        for strat, g in df.groupby("strategy"):
            stats = g.groupby(x)[metric].apply(lambda s: pd.Series(mean_ci(s), index=["m", "ci"])).unstack()
            ax.plot(stats.index, stats["m"], marker="o", ms=4, color=COLOURS[strat], label=strat)
            ax.fill_between(stats.index, stats["m"] - stats["ci"], stats["m"] + stats["ci"], color=COLOURS[strat], alpha=0.18, lw=0)
        ax.set_xlabel(xlabel)
        ax.set_ylabel(LABELS[metric])
        style(ax)
    axes[0, 0].legend(frameon=False)
    fig.suptitle(f"{title}  (mean and 95% CI, n = {int(df.groupby(['strategy', x]).size().min())} seeds)", fontweight="bold")
    fig.tight_layout()
    fig.savefig(out, dpi=140)
    plt.close(fig)


def bars(df: pd.DataFrame, group: str, metrics: list[str], title: str, out: Path) -> None:
    keys = list(df[group].drop_duplicates())
    fig, axes = plt.subplots(1, len(metrics), figsize=(4.2 * len(metrics), 4.2))
    for ax, metric in zip(np.atleast_1d(axes), metrics):
        for i, key in enumerate(keys):
            m, ci = mean_ci(df.loc[df[group] == key, metric])
            colour = COLOURS.get(str(key).split(" ")[0], "#0e7490")
            ax.bar(i, m, yerr=ci, color=colour, alpha=0.85, capsize=4)
        ax.set_xticks(range(len(keys)), keys, rotation=15, ha="right")
        ax.set_ylabel(LABELS[metric])
        style(ax)
    fig.suptitle(f"{title}  (mean and 95% CI)", fontweight="bold")
    fig.tight_layout()
    fig.savefig(out, dpi=140)
    plt.close(fig)


def summary_rows(name: str, df: pd.DataFrame) -> pd.DataFrame:
    factors = [c for c in df.columns if c in {"strategy", "drought_severity", "sensor_coverage", "sensor_failure_rate",
                                              "message_loss", "coordinator_failure_tick", "num_crews", "num_zones",
                                              "num_junctions"} and df[c].nunique() > 1]
    metrics = ["water_lost_pct", "unmet_pct", "gini_mean", "mean_time_to_detect_h", "mean_time_to_repair_h",
               "false_positives", "missed_leaks", "messages_per_tick"]
    rows = []
    for key, g in df.groupby(factors):
        key = key if isinstance(key, tuple) else (key,)
        row = {"experiment": name, **dict(zip(factors, key)), "runs": len(g)}
        for m in metrics:
            mean, ci = mean_ci(g[m])
            row[m] = f"{mean:.2f} ± {ci:.2f}"
        rows.append(row)
    return pd.DataFrame(rows)


def markdown_table(df: pd.DataFrame) -> str:
    head = "| " + " | ".join(df.columns) + " |"
    sep = "|" + "|".join("---" for _ in df.columns) + "|"
    body = ["| " + " | ".join(str(v) for v in row) + " |" for row in df.itertuples(index=False)]
    return chr(10).join([head, sep, *body])


def main() -> None:
    plt.rcParams.update({"font.family": "sans-serif", "axes.titleweight": "bold"})
    tables = []
    for name in ["X-STRATEGY", "X-SENSORS", "X-FAILURE", "X-LOSS", "X-COORD", "X-CREWS", "X-SCALE"]:
        path = RESULTS / f"{name}.csv"
        if not path.exists():
            print(f"skip {name}: no CSV")
            continue
        df = pd.read_csv(path)
        out = RESULTS / f"{name}.png"
        if name in PLAN:
            x, xlabel, metrics = PLAN[name]
            lines(df, x, xlabel, metrics, name, out)
        elif name == "X-COORD":
            df["setting"] = np.where(df.strategy == "centralised",
                                     np.where(df.coordinator_failure_tick > 0, "centralised (fails t=300)", "centralised"),
                                     "decentralised")
            bars(df, "setting", ["unmet_pct", "gini_mean", "mean_time_to_repair_h", "water_lost_pct"], name, out)
        else:
            df["size"] = df.num_zones.astype(str) + " zones / " + df.num_junctions.astype(str) + " junctions"
            df = df.sort_values(["num_zones", "num_junctions"])
            fig, axes = plt.subplots(1, 3, figsize=(15, 4.4))
            for ax, metric in zip(axes, ["messages_per_tick", "mean_time_to_repair_h", "unmet_pct"]):
                for strat, g in df.groupby("strategy"):
                    stats = g.groupby("size", sort=False)[metric].apply(lambda s: pd.Series(mean_ci(s), index=["m", "ci"])).unstack()
                    ax.errorbar(range(len(stats)), stats["m"], yerr=stats["ci"], marker="o", ms=4, capsize=3, color=COLOURS[strat], label=strat)
                ax.set_xticks(range(len(stats)), stats.index, rotation=40, ha="right", fontsize=7)
                ax.set_ylabel(LABELS[metric])
                style(ax)
            axes[0].legend(frameon=False)
            fig.suptitle("X-SCALE  (mean and 95% CI)", fontweight="bold")
            fig.tight_layout()
            fig.savefig(out, dpi=140)
            plt.close(fig)
        tables.append(summary_rows(name, pd.read_csv(path)))
        print("wrote", out.name)
    if tables:
        allrows = pd.concat(tables, ignore_index=True)
        allrows.to_csv(RESULTS / "summary.csv", index=False)
        md = ["# Experiment summary (mean ± 95% CI over seeds)", ""]
        for name, g in allrows.groupby("experiment", sort=False):
            g = g.dropna(axis=1, how="all").drop(columns="experiment")
            md += [f"## {name}", "", markdown_table(g), ""]
        (RESULTS / "summary.md").write_text("\n".join(md), encoding="utf-8")
        print("wrote summary.csv, summary.md")


if __name__ == "__main__":
    main()
