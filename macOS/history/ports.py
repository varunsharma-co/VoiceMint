"""History domain ports, entry models, and settings."""

from dataclasses import dataclass
from typing import Protocol


@dataclass(frozen=True)
class HistorySettings:
    """Retention capacity and periodic disk flush interval for session history."""

    max_history_messages: int
    history_save_interval_minutes: float


@dataclass(frozen=True)
class HistoryEntry:
    """Single persisted or buffered dictation session entry."""

    timestamp: str
    text: str


class HistoryStorePort(Protocol):
    """Port for buffering, flushing, querying, and hot-reloading session history."""

    def record_session(self, text: str) -> bool:
        """Record non-empty finalized dictation text; return True if recorded."""

    def flush(self) -> bool:
        """Persist buffered sessions to disk atomically; return True on success."""

    def get_recent_history(self, limit: int = 3) -> list[HistoryEntry]:
        """Return up to `limit` most recent entries (newest first) across disk and memory."""

    def update_settings(self, settings: HistorySettings) -> None:
        """Apply updated history retention and flush interval settings."""

    def close(self) -> None:
        """Flush any remaining buffered sessions and release background resources."""
