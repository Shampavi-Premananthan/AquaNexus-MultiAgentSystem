"""Common base class: every agent talks only through the model's MessageBus."""
from __future__ import annotations

from typing import TYPE_CHECKING, Any

import mesa

from ..messaging import Message, Performative

if TYPE_CHECKING:
    from ..model import WaterNetworkModel


class WaterAgent(mesa.Agent):
    """A Mesa agent with a zone (``None`` for crews and the coordinator) and messaging helpers."""

    role = "agent"
    model: WaterNetworkModel

    def __init__(self, model: WaterNetworkModel, zone: int | None) -> None:
        super().__init__(model)
        self.zone = zone
        model.bus.register(self.unique_id, zone, self.role)

    def send(self, receiver: int, performative: Performative, content: dict[str, Any],
             conversation: str | None = None) -> Message:
        return self.model.bus.send(self.unique_id, receiver, performative, content, conversation)

    def take(self, topic: str | None = None,
             performatives: tuple[Performative, ...] | None = None) -> list[Message]:
        return self.model.bus.take(self.unique_id, topic, performatives)
