"""STT domain ports, settings, and errors."""

from dataclasses import dataclass
from typing import Protocol


@dataclass(frozen=True)
class AudioSettings:
    """Capture format parameters required by an audio input source."""

    sample_rate: int
    channels: int
    frames_per_block: int


class MicrophoneOpenError(Exception):
    """The default input rejected the capture format."""

    def __init__(self, device_name: str, portaudio_error: str) -> None:
        self.device_name = device_name
        self.portaudio_error = portaudio_error
        super().__init__(f"{device_name}: {portaudio_error}")


class AudioSource(Protocol):
    """Port for capturing PCM blocks and device warnings from an audio input."""

    def open(self) -> str:
        """Open the input and return the device name.

        Raise `MicrophoneOpenError` when the device rejects the capture format.
        `device_name` and `portaudio_error` are the two facts the session prints.
        """

    def read(self, timeout: float) -> bytes | None:
        """Return the next PCM block, or None when the wait expires."""

    def take_warning(self) -> str | None:
        """Return one pending PortAudio status warning, or None."""

    def close(self) -> None:
        """Release the input. Must be safe to call more than once."""


@dataclass(frozen=True)
class SessionSettings:
    """Timeout and shutdown parameters for a dictation session."""

    receive_timeout_seconds: float
    send_poll_timeout_seconds: float
    sender_join_timeout_seconds: float


class TranscriptView(Protocol):
    """Output boundary for live transcript lines, warnings, and errors."""

    def listening(self, device_name: str) -> None:
        """Announce that capture has started on `device_name`."""

    def partial_line(self, text: str) -> None:
        """Render or update the current in-progress utterance."""

    def final_utterance(self, text: str) -> None:
        """Commit a finalized utterance."""

    def end_partial_line(self) -> None:
        """Close any open partial line cleanly."""

    def warning(self, text: str) -> None:
        """Report a non-fatal warning without tearing the open partial line."""

    def notice(self, text: str) -> None:
        """Close any open partial line and report a lifecycle notice."""

    def error(self, text: str) -> None:
        """Report a fatal session error."""
