"""macOS AppKit NSSound audio chime and osascript desktop notification adapter."""

import logging
import queue
import subprocess
import threading
from enum import StrEnum
from pathlib import Path

import AppKit
import objc

from utils import one_line


class _ChimeKind(StrEnum):
    START = "start"
    STOP = "stop"


def _escape_applescript(text: str) -> str:
    """Normalize to one line and escape characters significant in AppleScript strings."""
    return one_line(text).replace("\\", "\\\\").replace('"', '\\"')


class MacOSFeedbackPort:
    """In-process AppKit.NSSound chimes and FIFO non-blocking osascript notifications."""

    def __init__(
        self,
        *,
        start_chime_path: Path,
        stop_chime_path: Path,
        notification_timeout_seconds: float,
        logger: logging.Logger | None = None,
    ) -> None:
        self._start_chime_path = start_chime_path
        self._stop_chime_path = stop_chime_path
        self._notification_timeout_seconds = notification_timeout_seconds
        self._logger = logger
        self._lock = threading.Lock()
        self._active_sounds: dict[_ChimeKind, AppKit.NSSound] = {}
        self._notification_queue: queue.Queue[str] = queue.Queue()
        self._notification_worker: threading.Thread | None = None

    def play_start_chime(self) -> None:
        """Play the configured start chime WAV file, warning gracefully if unavailable."""
        self._play_chime(_ChimeKind.START, self._start_chime_path)

    def play_stop_chime(self) -> None:
        """Play the configured stop chime WAV file, warning gracefully if unavailable."""
        self._play_chime(_ChimeKind.STOP, self._stop_chime_path)

    def send_notification(self, title: str, message: str) -> None:
        """Enqueue a macOS notification via `osascript` in FIFO order without blocking."""
        script = (
            f'display notification "{_escape_applescript(message)}" '
            f'with title "{_escape_applescript(title)}"'
        )
        self._notification_queue.put(script)
        with self._lock:
            if self._notification_worker is None or not self._notification_worker.is_alive():
                worker = threading.Thread(
                    target=self._notification_loop,
                    name="voicemint-notification",
                    daemon=True,
                )
                self._notification_worker = worker
                worker.start()

    def _play_chime(self, kind: _ChimeKind, path: Path) -> None:
        try:
            if not path.is_file():
                self._warn("Missing %s chime audio file: %s", kind.value, path)
                return
            with objc.autorelease_pool():
                sound = AppKit.NSSound.alloc().initWithContentsOfFile_byReference_(
                    str(path), False
                )
                if sound is None:
                    self._warn("Could not load %s chime audio file: %s", kind.value, path)
                    return
                with self._lock:
                    previous = self._active_sounds.get(kind)
                    if previous is not None:
                        previous.stop()
                    # Retain the NSSound instance across async CoreAudio playback.
                    self._active_sounds[kind] = sound
                if not sound.play():
                    self._warn("Could not play %s chime audio file: %s", kind.value, path)
        except Exception as exc:
            self._warn("Unexpected %s chime error for %s: %s", kind.value, path, one_line(exc))

    def _notification_loop(self) -> None:
        while True:
            script = self._notification_queue.get()
            try:
                self._run_osascript(script)
            finally:
                self._notification_queue.task_done()

    def _run_osascript(self, script: str) -> None:
        cmd = ["osascript", "-e", script]
        try:
            result = subprocess.run(
                cmd,
                capture_output=True,
                text=True,
                check=False,
                timeout=self._notification_timeout_seconds,
            )
        except Exception as exc:
            self._warn("Desktop notification failed: %s", one_line(exc))
            return
        if result.returncode != 0:
            detail = one_line(result.stderr or result.stdout) or f"exit {result.returncode}"
            self._warn("Desktop notification failed: %s", detail)

    def _warn(self, msg: str, *args: object) -> None:
        if self._logger is not None:
            self._logger.warning(msg, *args)
