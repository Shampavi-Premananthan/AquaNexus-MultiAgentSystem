"""T14-T15: Gini and data collection."""
from __future__ import annotations

import numpy as np
import pytest

from watermas.metrics import METRIC_NAMES, gini
from watermas.model import STRATEGIES, WaterNetworkModel

from .conftest import run


def test_t14_gini() -> None:
    assert gini([0.7, 0.7, 0.7, 0.7]) == 0.0
    assert gini([1.0] * 10) == 0.0
    for values in ([0.2, 0.9, 1.0], [0.0, 1.0], list(np.random.default_rng(1).random(50))):
        assert 0.0 < gini(values) < 1.0
    assert gini([0.0, 0.0, 0.0, 1.0]) == pytest.approx(0.75)
    assert gini([]) == 0.0


@pytest.mark.parametrize("strategy", STRATEGIES)
def test_t15_metrics_every_tick_without_nans(strategy: str) -> None:
    model = WaterNetworkModel(strategy=strategy, seed=5, leak_rate_per_day=3.0, drought_severity=0.2,
                              sensor_failure_rate=0.2, message_loss=0.2, warmup_ticks=48)
    run(model, 150)
    df = model.datacollector.get_model_vars_dataframe()
    assert len(df) == 150
    assert list(df.columns) == METRIC_NAMES
    assert not df.isna().any().any()
    assert np.isfinite(df.to_numpy(dtype=float)).all()
