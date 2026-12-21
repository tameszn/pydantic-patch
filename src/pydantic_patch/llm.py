from typing import Protocol


class ModelCaller(Protocol):
    def complete(self, model: str, messages: list[dict[str, str]]) -> str:
        """Return raw model output text for the given chat messages."""
        ...