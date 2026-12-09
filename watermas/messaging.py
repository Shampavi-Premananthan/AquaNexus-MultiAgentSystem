"""FIPA-style message passing between agents.

Every cross-agent interaction travels through a :class:`MessageBus`. The bus queues messages, delivers
them after ``delay`` ticks, drops each one with probability ``loss`` and keeps counters and an
optional log that can be exported to CSV (used to draw the sequence diagrams in ``report/``).
"""
from __future__ import annotations

import csv
import random
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path
from typing import Any


class Performative(str, Enum):
    """FIPA ACL communicative acts used in the model."""

    INFORM = "inform"
    REQUEST = "request"
    PROPOSE = "propose"
    ACCEPT = "accept-proposal"
    REJECT = "reject-proposal"
    CFP = "cfp"
    FAILURE = "failure"
    CANCEL = "cancel"


PERFORMATIVES: list[str] = [p.value for p in Performative]


@dataclass
class Message:
    """A single ACL message. ``content`` always carries a ``topic`` key."""

    id: int
    sender: int
    receiver: int
    performative: Performative
    content: dict[str, Any]
    conversation: str | None
    sent_at: int
    deliver_at: int

    @property
    def topic(self) -> str:
        return str(self.content.get("topic", ""))


@dataclass
class _LogRow:
    msg: Message
    status: str = "pending"
    delivered_tick: int | None = None


@dataclass
class MessageBus:
    """Queues, delays, drops and delivers messages; counts everything.

    Args:
        rng: random source for message loss (the model's ``random`` so one seed controls all).
        loss: probability that a message is dropped at delivery time.
        delay: delivery delay in ticks (0 = delivered at the next delivery call of the same tick).
        keep_log: keep every message for :meth:`export_log` (disable in batch experiments).
    """

    rng: random.Random
    loss: float = 0.0
    delay: int = 0
    keep_log: bool = True
    _queue: list[Message] = field(default_factory=list)
    _inboxes: dict[int, list[Message]] = field(default_factory=lambda: defaultdict(list))
    _zones: dict[int, int | None] = field(default_factory=dict)
    _roles: dict[int, str] = field(default_factory=dict)
    _next_id: int = 0
    _log: list[_LogRow] = field(default_factory=list)
    _log_index: dict[int, _LogRow] = field(default_factory=dict)
    sent: Counter = field(default_factory=Counter)
    delivered: Counter = field(default_factory=Counter)
    dropped: Counter = field(default_factory=Counter)
    inter_zone_sent: int = 0
    tick_sent: Counter = field(default_factory=Counter)
    tick_arcs: list[tuple[int | None, int | None, str]] = field(default_factory=list)
    _current_tick: int = 0

    def register(self, agent_id: int, zone: int | None, role: str) -> None:
        """Register an agent's zone and role (used for inter-zone counts and the log)."""
        self._zones[agent_id] = zone
        self._roles[agent_id] = role

    def zone_of(self, agent_id: int) -> int | None:
        return self._zones.get(agent_id)

    def role_of(self, agent_id: int) -> str:
        return self._roles.get(agent_id, "?")

    def is_inter_zone(self, sender: int, receiver: int) -> bool:
        """True when both ends belong to (different) zones."""
        a, b = self._zones.get(sender), self._zones.get(receiver)
        return a is not None and b is not None and a != b

    def begin_tick(self, tick: int) -> None:
        """Reset the per-tick counters."""
        self._current_tick = tick
        self.tick_sent = Counter()
        self.tick_arcs = []

    def send(
        self,
        sender: int,
        receiver: int,
        performative: Performative,
        content: dict[str, Any],
        conversation: str | None = None,
        tick: int | None = None,
    ) -> Message:
        """Queue a message for delivery after ``delay`` ticks."""
        now = self._current_tick if tick is None else tick
        msg = Message(self._next_id, sender, receiver, Performative(performative), dict(content),
                      conversation, now, now + self.delay)
        self._next_id += 1
        self._queue.append(msg)
        self.sent[msg.performative.value] += 1
        self.tick_sent[msg.performative.value] += 1
        if self.is_inter_zone(sender, receiver):
            self.inter_zone_sent += 1
        if self.keep_log:
            row = _LogRow(msg)
            self._log.append(row)
            self._log_index[msg.id] = row
        return msg

    def deliver(self, tick: int) -> int:
        """Move every due message to its receiver's inbox, dropping each with probability ``loss``."""
        due = [m for m in self._queue if m.deliver_at <= tick]
        if not due:
            return 0
        self._queue = [m for m in self._queue if m.deliver_at > tick]
        count = 0
        for msg in due:
            lost = self.loss > 0 and self.rng.random() < self.loss
            row = self._log_index.get(msg.id)
            if lost:
                self.dropped[msg.performative.value] += 1
                if row:
                    row.status = "dropped"
                continue
            self._inboxes[msg.receiver].append(msg)
            self.delivered[msg.performative.value] += 1
            count += 1
            if row:
                row.status, row.delivered_tick = "delivered", tick
            if self.is_inter_zone(msg.sender, msg.receiver) or self._zones.get(msg.sender) is None \
                    or self._zones.get(msg.receiver) is None:
                self.tick_arcs.append((msg.sender, msg.receiver, msg.performative.value))
        return count

    def take(self, agent_id: int, topic: str | None = None,
             performatives: tuple[Performative, ...] | None = None) -> list[Message]:
        """Remove and return the messages in an inbox that match ``topic`` and ``performatives``."""
        inbox = self._inboxes.get(agent_id)
        if not inbox:
            return []
        keep: list[Message] = []
        out: list[Message] = []
        for msg in inbox:
            ok = (topic is None or msg.topic == topic) and (
                performatives is None or msg.performative in performatives)
            (out if ok else keep).append(msg)
        self._inboxes[agent_id] = keep
        return out

    def discard(self, agent_id: int) -> None:
        """Throw away an agent's inbox (used when an agent has failed)."""
        self._inboxes[agent_id] = []

    @property
    def total_sent(self) -> int:
        return sum(self.sent.values())

    def log_rows(self) -> list[dict[str, Any]]:
        """The message log as dictionaries."""
        rows = []
        for r in self._log:
            m = r.msg
            rows.append({
                "id": m.id, "sent_at": m.sent_at, "deliver_at": m.deliver_at,
                "delivered_tick": r.delivered_tick, "status": r.status,
                "sender": m.sender, "sender_role": self.role_of(m.sender), "sender_zone": self.zone_of(m.sender),
                "receiver": m.receiver, "receiver_role": self.role_of(m.receiver),
                "receiver_zone": self.zone_of(m.receiver), "performative": m.performative.value,
                "topic": m.topic, "conversation": m.conversation or "",
                "content": {k: v for k, v in m.content.items() if k != "topic"},
            })
        return rows

    def export_log(self, path: str | Path) -> Path:
        """Write the message log to CSV and return the path."""
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        rows = self.log_rows()
        fields = ["id", "sent_at", "deliver_at", "delivered_tick", "status", "sender", "sender_role",
                  "sender_zone", "receiver", "receiver_role", "receiver_zone", "performative", "topic",
                  "conversation", "content"]
        with path.open("w", newline="", encoding="utf-8") as fh:
            writer = csv.DictWriter(fh, fieldnames=fields)
            writer.writeheader()
            writer.writerows(rows)
        return path
