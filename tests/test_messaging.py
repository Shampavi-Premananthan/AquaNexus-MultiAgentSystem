"""T5-T6: MessageBus and reproducibility."""
from __future__ import annotations

import csv
import random

import pandas as pd

from watermas.messaging import MessageBus, Performative
from watermas.model import WaterNetworkModel

from .conftest import run


def _bus(loss: float = 0.0, delay: int = 0) -> MessageBus:
    bus = MessageBus(random.Random(1), loss, delay)
    bus.register(1, 0, "a")
    bus.register(2, 1, "b")
    return bus


def test_t5_delay_is_respected() -> None:
    bus = _bus(delay=2)
    bus.begin_tick(0)
    bus.send(1, 2, Performative.INFORM, {"topic": "x"})
    for tick in (0, 1):
        bus.deliver(tick)
        assert bus.take(2) == []
    bus.deliver(2)
    msgs = bus.take(2)
    assert len(msgs) == 1 and msgs[0].sent_at == 0 and msgs[0].deliver_at == 2


def test_t5_full_loss_delivers_nothing() -> None:
    bus = _bus(loss=1.0)
    for _ in range(50):
        bus.send(1, 2, Performative.REQUEST, {"topic": "x"})
    bus.deliver(0)
    assert bus.take(2) == []
    assert bus.dropped["request"] == 50 and sum(bus.delivered.values()) == 0


def test_t5_counts_and_log(tmp_path) -> None:
    bus = _bus()
    bus.send(1, 2, Performative.CFP, {"topic": "repair"}, conversation="c1")
    bus.send(2, 1, Performative.PROPOSE, {"topic": "repair", "eta": 3}, conversation="c1")
    bus.send(1, 2, Performative.ACCEPT, {"topic": "repair"}, conversation="c1")
    bus.deliver(0)
    assert bus.sent == {"cfp": 1, "propose": 1, "accept-proposal": 1}
    assert bus.total_sent == 3 and bus.inter_zone_sent == 3
    assert [m.performative for m in bus.take(2)] == [Performative.CFP, Performative.ACCEPT]
    path = bus.export_log(tmp_path / "log.csv")
    rows = list(csv.DictReader(path.open()))
    assert len(rows) == 3 and {r["status"] for r in rows} == {"delivered"}
    assert rows[1]["performative"] == "propose" and rows[1]["conversation"] == "c1"


def test_t5_take_filters_by_topic() -> None:
    bus = _bus()
    bus.send(1, 2, Performative.INFORM, {"topic": "a"})
    bus.send(1, 2, Performative.INFORM, {"topic": "b"})
    bus.deliver(0)
    assert [m.topic for m in bus.take(2, topic="b")] == ["b"]
    assert [m.topic for m in bus.take(2)] == ["a"]


def _frame(seed: int, strategy: str) -> pd.DataFrame:
    model = WaterNetworkModel(strategy=strategy, seed=seed, message_loss=0.1, sensor_failure_rate=0.1,
                              leak_rate_per_day=3.0, warmup_ticks=48, log_messages=False)
    return run(model, 120).datacollector.get_model_vars_dataframe()


def test_t6_same_seed_identical_runs() -> None:
    for strategy in ("decentralised", "centralised"):
        pd.testing.assert_frame_equal(_frame(11, strategy), _frame(11, strategy))
    assert not _frame(11, "decentralised").equals(_frame(12, "decentralised"))
