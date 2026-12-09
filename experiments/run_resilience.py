"""Paired scenario comparison, written separately from historical results."""
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import pandas as pd
from watermas.model import WaterNetworkModel, STRATEGIES

def main():
    rows = []
    for seed in range(5):
        for strategy in STRATEGIES:
            for outage in (0, 240):
                m = WaterNetworkModel(seed=seed, strategy=strategy, disruption_tick=outage,
                                      disruption_duration=48, drought_severity=.2,
                                      leak_rate_per_day=2, max_ticks=336, log_messages=False)
                while m.running:
                    m.step()
                    if 240 <= m.tick-1 < 288:
                        s = m.state
                        crit = m.net.hospital
                        rows.append(dict(seed=seed, strategy=strategy, outage_tick=outage,
                                         tick=m.tick-1, demand=float(s.demand.sum()),
                                         delivered=float(s.delivered.sum()),
                                         critical_demand=float(s.demand[crit].sum()),
                                         critical_delivered=float(s.delivered[crit].sum()),
                                         messages=sum(m.bus.tick_sent.values()),
                                         active_transfer_links=len(s.transfers),
                                         closed_links=len(m.closed_mains)))
    out = Path(__file__).parent/'resilience_results'
    out.mkdir(exist_ok=True)
    df = pd.DataFrame(rows)
    df.to_csv(out/'ticks.csv', index=False)
    summary = df.groupby(['seed','strategy','outage_tick'],as_index=False).sum(numeric_only=True)
    summary['unmet_pct'] = 100*(1-summary.delivered/summary.demand)
    summary['critical_unmet_pct'] = 100*(1-summary.critical_delivered/summary.critical_demand.replace(0,float('nan')))
    summary.drop(columns=['tick']).to_csv(out/'per_seed.csv',index=False)
    print(summary.groupby(['strategy','outage_tick'])[['unmet_pct','critical_unmet_pct','messages']].mean())
if __name__ == '__main__':
    main()
