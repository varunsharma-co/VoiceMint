"""Thread-safe session history store with bounded capacity and atomic UTF-8 JSON persistence."""

import atexit
import json
import logging
import threading
from datetime import datetime
from pathlib import Path
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, StrictInt, StrictStr, field_validator

from utils import one_line, write_text_atomically

from .ports import HistoryEntry, HistorySettings

_TIMER_THREAD_NAME = "voicemint-history-flush-timer"


class _ValidatedHistorySettings(BaseModel):
    """Pydantic boundary validator for runtime `HistorySettings` updates."""

    model_config = ConfigDict(frozen=True, allow_inf_nan=False)

    max_history_messages: StrictInt = Field(gt=0)
    history_save_interval_minutes: float = Field(gt=0.0)

    @field_validator("max_history_messages", "history_save_interval_minutes", mode="before")
    @classmethod
    def _reject_booleans(cls, value: object) -> object:
        if isinstance(value, bool):
            raise ValueError("Boolean values are not valid for numeric history settings")
        return value


class _PersistedHistoryItem(BaseModel):
    """Pydantic boundary model for a single entry read from `history.json`."""

    model_config = ConfigDict(extra="ignore")

    timestamp: Any = ""
    text: StrictStr

    @field_validator("text")
    @classmethod
    def _strip_non_empty_text(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("History entry text must not be empty")
        return cleaned


def _validate_settings(settings: HistorySettings) -> None:
    _ValidatedHistorySettings.model_validate(
        {
            "max_history_messages": settings.max_history_messages,
            "history_save_interval_minutes": settings.history_save_interval_minutes,
        }
    )


class HistoryStore:
    """Buffer completed dictation sessions in memory and persist bounded JSON history."""

    def __init__(
        self,
        history_file: Path,
        settings: HistorySettings,
        *,
        logger: logging.Logger | None = None,
    ) -> None:
        _validate_settings(settings)
        self._history_file = history_file
        self._settings = settings
        self._logger = logger
        self._lock = threading.Lock()
        self._pending: list[HistoryEntry] = []
        self._closed = False
        self._generation = 0
        self._timer: threading.Timer | None = None
        self._atexit_registered = True

        atexit.register(self.close)

        with self._lock:
            self._trim_disk_to_capacity_locked(self._settings.max_history_messages)
            self._arm_timer_locked()

    def record_session(self, text: str) -> bool:
        """Append non-empty `text` to the in-memory buffer, enforcing `max_history_messages`."""
        cleaned = text.strip()
        if not cleaned:
            return False

        with self._lock:
            if self._closed:
                return False
            entry = HistoryEntry(
                timestamp=datetime.now().astimezone().isoformat(timespec="seconds"),
                text=cleaned,
            )
            self._pending.append(entry)
            cap = self._settings.max_history_messages
            if len(self._pending) > cap:
                self._pending = self._pending[-cap:]
        return True

    def flush(self) -> bool:
        """Merge disk and pending entries, enforce capacity, and write UTF-8 JSON atomically."""
        return self._flush(reason="")

    def get_recent_history(self, limit: int = 3) -> list[HistoryEntry]:
        """Return up to `limit` newest entries across disk and pending memory."""
        if limit <= 0:
            return []
        with self._lock:
            disk_entries = self._read_disk_entries_locked()
            combined = (disk_entries + self._pending)[-self._settings.max_history_messages :]
        return list(reversed(combined[-limit:]))

    def update_settings(self, settings: HistorySettings) -> None:
        """Apply updated retention capacity and reschedule the flush timer if interval changed."""
        _validate_settings(settings)
        old_timer: threading.Timer | None = None
        rescheduled = False
        with self._lock:
            if self._closed:
                return
            prev_interval = self._settings.history_save_interval_minutes
            self._settings = settings
            cap = settings.max_history_messages
            if len(self._pending) > cap:
                self._pending = self._pending[-cap:]

            disk_keep = cap - len(self._pending)
            self._trim_disk_to_capacity_locked(disk_keep)

            if settings.history_save_interval_minutes != prev_interval:
                old_timer = self._cancel_timer_locked()
                self._arm_timer_locked()
                rescheduled = True

        if old_timer is not None and old_timer is not threading.current_thread():
            old_timer.join(timeout=0.5)
        if rescheduled and self._logger is not None:
            self._logger.info(
                "Updated history settings (max_history_messages=%d, save_interval=%g min)",
                settings.max_history_messages,
                settings.history_save_interval_minutes,
            )

    def close(self) -> None:
        """Stop the background flush timer, unregister atexit, and flush pending entries."""
        with self._lock:
            if self._closed:
                return
            self._closed = True
            self._generation += 1
            timer = self._cancel_timer_locked()
            unregister_atexit = self._atexit_registered
            self._atexit_registered = False

        if unregister_atexit:
            try:
                atexit.unregister(self.close)
            except Exception:
                pass

        if timer is not None and timer is not threading.current_thread():
            timer.join(timeout=0.5)

        self._flush(reason=" on shutdown")

    def _flush(self, *, reason: str) -> bool:
        with self._lock:
            if not self._pending:
                return True
            disk_entries = self._read_disk_entries_locked()
            cap = self._settings.max_history_messages
            combined = (disk_entries + self._pending)[-cap:]
            if not self._write_entries_locked(combined):
                return False
            flushed_count = len(self._pending)
            self._pending.clear()

        if self._logger is not None:
            self._logger.info(
                "Flushed %d session history entries to %s%s",
                flushed_count,
                self._history_file,
                reason,
            )
        return True

    def _arm_timer_locked(self) -> None:
        self._generation += 1
        generation = self._generation
        interval_seconds = self._settings.history_save_interval_minutes * 60.0
        timer = threading.Timer(interval_seconds, self._on_timer, args=(generation,))
        timer.daemon = True
        timer.name = _TIMER_THREAD_NAME
        self._timer = timer
        timer.start()

    def _cancel_timer_locked(self) -> threading.Timer | None:
        timer = self._timer
        self._timer = None
        if timer is not None:
            timer.cancel()
        return timer

    def _on_timer(self, generation: int) -> None:
        with self._lock:
            if self._closed or generation != self._generation:
                return

        self.flush()

        with self._lock:
            if self._closed or generation != self._generation:
                return
            self._timer = None
            self._arm_timer_locked()

    def _read_disk_entries_locked(self) -> list[HistoryEntry]:
        if not self._history_file.exists():
            return []
        try:
            raw = self._history_file.read_text(encoding="utf-8")
            parsed = json.loads(raw)
        except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
            if self._logger is not None:
                self._logger.error(
                    "Failed to read history from %s: %s",
                    self._history_file,
                    one_line(exc),
                )
            return []

        if not isinstance(parsed, list):
            if self._logger is not None:
                self._logger.warning(
                    "Ignoring malformed history payload in %s: expected JSON array",
                    self._history_file,
                )
            return []

        entries: list[HistoryEntry] = []
        for item in parsed:
            if not isinstance(item, dict):
                continue
            try:
                validated = _PersistedHistoryItem.model_validate(item)
            except ValueError:
                continue
            raw_ts = validated.timestamp
            timestamp = raw_ts if isinstance(raw_ts, str) else str(raw_ts)
            entries.append(HistoryEntry(timestamp=timestamp, text=validated.text))
        return entries

    def _trim_disk_to_capacity_locked(self, disk_keep: int) -> None:
        if not self._history_file.exists():
            return
        disk_entries = self._read_disk_entries_locked()
        if len(disk_entries) <= disk_keep:
            return
        retained = disk_entries[-disk_keep:] if disk_keep > 0 else []
        self._write_entries_locked(retained)

    def _write_entries_locked(self, entries: list[HistoryEntry]) -> bool:
        payload = json.dumps(
            [{"timestamp": entry.timestamp, "text": entry.text} for entry in entries],
            indent=2,
            ensure_ascii=False,
        ) + "\n"
        try:
            write_text_atomically(self._history_file, payload)
            return True
        except OSError as exc:
            if self._logger is not None:
                self._logger.error(
                    "Failed to write history to %s: %s",
                    self._history_file,
                    one_line(exc),
                )
            return False
