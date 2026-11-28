"""Chunked clipboard text injector with Ghost Paste Prevention backup/restore."""

import logging
import threading
import time
from collections.abc import Callable

from .ports import ClipboardPort, ClipboardSettings, PasteboardSnapshot

_TERMINAL_PUNCTUATION = frozenset({".", "?", "!", "।"})


def _ends_with_terminal_punctuation(text: str) -> bool:
    stripped = text.strip()
    return bool(stripped) and stripped[-1] in _TERMINAL_PUNCTUATION


class ClipboardInjector:
    """Accumulate finalized utterances and bulk-paste via Cmd+V with pasteboard restoration."""

    def __init__(
        self,
        port: ClipboardPort,
        settings: ClipboardSettings,
        *,
        sleep_fn: Callable[[float], None] = time.sleep,
        logger: logging.Logger | None = None,
    ) -> None:
        self._port = port
        self._settings = settings
        self._sleep = sleep_fn
        self._logger = logger
        self._lock = threading.Lock()
        self._buffer = ""

    def update_settings(self, settings: ClipboardSettings) -> None:
        """Apply updated clipboard flush thresholds and restore delay thread-safely."""
        with self._lock:
            self._settings = settings

    def inject(self, text: str) -> bool:
        """Append finalized `text` to the buffer and flush when thresholds are met."""
        cleaned = text.strip()
        if not cleaned:
            return True

        with self._lock:
            self._buffer = f"{self._buffer} {cleaned}" if self._buffer else cleaned
            word_count = len(self._buffer.split())
            ideal_threshold = self._settings.ideal_flush_word_count
            failsafe_threshold = ideal_threshold * self._settings.failsafe_flush_multiplier

            should_flush = False
            if word_count >= ideal_threshold and _ends_with_terminal_punctuation(self._buffer):
                if self._logger is not None:
                    self._logger.info("Clipboard ideal flush triggered (%d words)", word_count)
                should_flush = True
            elif word_count >= failsafe_threshold:
                if self._logger is not None:
                    self._logger.info("Clipboard failsafe flush triggered (%d words)", word_count)
                should_flush = True

            if not should_flush:
                return True
            return self._flush_locked()

    def flush(self) -> bool:
        """Flush any remaining buffered text via Ghost Paste Prevention."""
        with self._lock:
            return self._flush_locked()

    def _flush_locked(self) -> bool:
        pending = self._buffer.strip()
        if not pending:
            self._buffer = ""
            return True

        payload = f"{pending} "
        self._buffer = ""

        if not self._port.is_accessibility_trusted():
            if self._logger is not None:
                self._logger.warning(
                    "Clipboard paste skipped: macOS Accessibility permission is not granted."
                )
            return False

        snapshot: PasteboardSnapshot | None = None
        try:
            snapshot = self._port.snapshot()
        except Exception as exc:
            if self._logger is not None:
                self._logger.warning("Could not snapshot pasteboard before paste: %s", exc)

        try:
            self._port.write_text(payload)
            self._port.post_cmd_v()
        except Exception as exc:
            if self._logger is not None:
                self._logger.error("Clipboard paste failed: %s", exc)
            if snapshot is not None:
                self._restore_quietly(snapshot)
            return False

        restore_delay = self._settings.clipboard_restore_delay_sec
        if restore_delay > 0:
            self._sleep(restore_delay)

        if snapshot is not None:
            self._restore_quietly(snapshot)

        if self._logger is not None:
            self._logger.info("Injected %d words via clipboard", len(pending.split()))
        return True

    def _restore_quietly(self, snapshot: PasteboardSnapshot) -> None:
        try:
            self._port.restore(snapshot)
        except Exception as exc:
            if self._logger is not None:
                self._logger.warning("Could not restore pasteboard after paste: %s", exc)
