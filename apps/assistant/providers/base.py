"""What the chat needs from an AI provider."""
from dataclasses import dataclass, field


class ProviderError(Exception):
    """The provider did not answer. The message is for the person and never holds what the provider said."""


@dataclass
class Call:
    id: str
    name: str
    arguments: str
    raw: dict  # As the provider sent it. Some need to get their own extra fields back.


@dataclass
class Answer:
    text: str = ''
    calls: list = field(default_factory=list)
    sent: int = 0
    received: int = 0
