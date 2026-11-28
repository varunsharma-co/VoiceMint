"""Text-injection domain ports, clipboard snapshot models, and settings."""

from dataclasses import dataclass
from typing import Protocol


@dataclass(frozen=True)
class PasteboardEntry:
    """Single UTI-typed data representation belonging to a pasteboard item."""

    uti: str
    data: bytes


@dataclass(frozen=True)
class PasteboardItemSnapshot:
    """Immutable snapshot of a single pasteboard item across all UTI data types."""

    entries: tuple[PasteboardEntry, ...]


@dataclass(frozen=True)
class PasteboardSnapshot:
    """Immutable snapshot of the full pasteboard contents (empty tuple if empty)."""

    items: tuple[PasteboardItemSnapshot, ...]


@dataclass(frozen=True)
class ClipboardSettings:
    """Tuning parameters for chunked clipboard buffering and paste restoration."""

    ideal_flush_word_count: int
    failsafe_flush_multiplier: float
    clipboard_restore_delay_sec: float


class AccessibilityPort(Protocol):
    """OS-boundary port checking whether macOS Accessibility trust is granted."""

    def is_accessibility_trusted(self) -> bool:
        """Return True when the current process has Accessibility permission."""


class ClipboardPort(AccessibilityPort, Protocol):
    """OS-boundary port abstracting Accessibility trust, pasteboard backup/restore, and Cmd+V."""

    def snapshot(self) -> PasteboardSnapshot:
        """Capture all pasteboard items and their raw typed payloads."""

    def write_text(self, text: str) -> None:
        """Replace pasteboard contents with plain UTF-8 `text`."""

    def restore(self, snapshot: PasteboardSnapshot) -> None:
        """Restore pasteboard contents from `snapshot` (or clear if empty)."""

    def post_cmd_v(self) -> None:
        """Synthesize a Cmd+V keystroke to the focused application."""


class TextInjector(Protocol):
    """Domain port for buffered text injection and explicit flush lifecycle."""

    def inject(self, text: str) -> bool:
        """Buffer finalized `text` and flush when flush thresholds are met."""

    def flush(self) -> bool:
        """Immediately flush any buffered text."""
