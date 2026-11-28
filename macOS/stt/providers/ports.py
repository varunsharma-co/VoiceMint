"""STT provider ports and typed payload models."""

from dataclasses import dataclass
from typing import Protocol


@dataclass(frozen=True)
class TranscriptUpdate:
    """Single rendered transcript increment produced by an assembler."""

    text: str
    is_final: bool


@dataclass(frozen=True)
class SonioxToken:
    """Validated token extracted from a Soniox server frame."""

    text: str
    is_final: bool


@dataclass(frozen=True)
class SonioxServerMessage:
    """Validated server frame parsed at the Soniox JSON boundary."""

    error_code: int | str | None
    error_message: str
    tokens: tuple[SonioxToken, ...]
    finished: bool


class ByteSocket(Protocol):
    """Port for sending text/binary frames and receiving text frames."""

    def connect(self) -> None:
        """Open the transport."""

    def send_text(self, text: str) -> None:
        """Send one text frame."""

    def send_bytes(self, data: bytes) -> None:
        """Send one binary frame."""

    def receive_text(self, timeout: float) -> str | None:
        """Return the next text frame, or None on timeout."""

    def close(self) -> None:
        """Close the transport. Must be safe to call more than once."""


class TranscriptAssembler(Protocol):
    """Port for turning validated server messages into transcript updates."""

    def apply(self, message: SonioxServerMessage) -> TranscriptUpdate | None:
        """Merge `message` into the utterance state and return any display update."""
