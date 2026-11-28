"""Resettable daemon-timer silence detector for active dictation sessions."""

import threading
from collections.abc import Callable


class SilenceDetector:
    """Invoke `on_timeout` after `silence_timeout_seconds` without a `reset`."""

    def __init__(
        self,
        on_timeout: Callable[[], None],
        silence_timeout_seconds: float,
    ) -> None:
        if silence_timeout_seconds <= 0:
            raise ValueError("silence_timeout_seconds must be positive")
        self._on_timeout = on_timeout
        self._timeout_seconds = silence_timeout_seconds
        self._lock = threading.Lock()
        self._timer: threading.Timer | None = None
        self._active = False
        self._generation = 0

    def start(self) -> None:
        """Start or restart the silence timeout countdown."""
        with self._lock:
            self._active = True
            self._arm_locked()

    def reset(self) -> None:
        """Cancel any pending timer and arm a new daemon timer if active."""
        with self._lock:
            if not self._active:
                return
            self._arm_locked()

    def cancel(self) -> None:
        """Cancel any pending timer and prevent stale callbacks from firing."""
        with self._lock:
            self._active = False
            self._generation += 1
            self._cancel_locked()

    def _arm_locked(self) -> None:
        self._cancel_locked()
        self._generation += 1
        generation = self._generation
        timer = threading.Timer(
            self._timeout_seconds,
            self._fire,
            args=(generation,),
        )
        timer.daemon = True
        timer.name = "voicemint-silence-timer"
        self._timer = timer
        timer.start()

    def _cancel_locked(self) -> None:
        if self._timer is not None:
            self._timer.cancel()
            self._timer = None

    def _fire(self, generation: int) -> None:
        with self._lock:
            if generation != self._generation or not self._active:
                return
            self._active = False
            self._timer = None
        self._on_timeout()
