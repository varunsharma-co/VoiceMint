"""GUI-agnostic session coordinator managing dictation states and main-thread UI updates."""

import logging
import threading
from collections.abc import Callable
from enum import StrEnum

from config import HISTORY_VIEWER_LIMIT
from history import HistoryEntry, HistoryStorePort
from stt import (
    AudioSource,
    ByteSocket,
    DictationSession,
    SessionSettings,
    SilenceDetector,
    SonioxSettings,
    TokenAssembler,
    TranscriptAssembler,
    TranscriptUpdate,
    TranscriptView,
)
from text_injection import AccessibilityPort, ClipboardPort, TextInjector
from utils import close_quietly, one_line

from .feedback import FeedbackPort
from .settings import (
    ConfigStorePort,
    SettingsFormInput,
    SettingsSaveResult,
    SettingsValues,
    save_settings_form,
    snapshot_to_settings_values,
)

_NOTIFICATION_TITLE = "VoiceMint"
_LISTENING_NOTIFICATION = "Listening..."
_STOPPED_NOTIFICATION = "Dictation stopped."

_ACCESSIBILITY_INSTRUCTIONS = (
    "Accessibility permission is required to paste dictated text (Cmd+V). "
    "Grant access in System Settings → Privacy & Security → Accessibility; "
    "VoiceMint will paste automatically once enabled."
)
_ACCESSIBILITY_PASTE_FAILED_MESSAGE = (
    "Could not paste dictated text because macOS Accessibility permission is missing. "
    "Grant access in System Settings → Privacy & Security → Accessibility; "
    "your next dictation will paste automatically without restarting VoiceMint."
)


class SessionState(StrEnum):
    """Observable lifecycle states of a dictation session."""

    STOPPED = "stopped"
    CONNECTING = "connecting"
    LISTENING = "listening"


class _ObservedTranscriptView:
    """Forward terminal output while logging lifecycle, warnings, and errors."""

    def __init__(
        self,
        inner: TranscriptView,
        logger: logging.Logger | None,
        on_error: Callable[[str], None],
    ) -> None:
        self._inner = inner
        self._logger = logger
        self._on_error = on_error

    def listening(self, device_name: str) -> None:
        if self._logger is not None:
            self._logger.info("Listening on %s", device_name)
        self._inner.listening(device_name)

    def partial_line(self, text: str) -> None:
        self._inner.partial_line(text)

    def final_utterance(self, text: str) -> None:
        self._inner.final_utterance(text)

    def end_partial_line(self) -> None:
        self._inner.end_partial_line()

    def warning(self, text: str) -> None:
        if self._logger is not None:
            self._logger.warning("PortAudio warning: %s", text)
        self._inner.warning(text)

    def notice(self, text: str) -> None:
        self._inner.notice(text)

    def error(self, text: str) -> None:
        if self._logger is not None:
            self._logger.error("%s", text)
        self._inner.error(text)
        self._on_error(text)


class AppController:
    """Coordinate DictationSession lifecycle, thread safety, and UI state dispatch."""

    def __init__(
        self,
        api_key: str,
        audio_factory: Callable[[], AudioSource],
        socket_factory: Callable[[], ByteSocket],
        view: TranscriptView,
        session_settings: SessionSettings,
        soniox_settings: SonioxSettings,
        on_state_change: Callable[[SessionState], None],
        shutdown_join_timeout_seconds: float,
        dispatch_to_main: Callable[[Callable[[], None]], None] | None = None,
        assembler_factory: Callable[[], TranscriptAssembler] = TokenAssembler,
        on_error: Callable[[str], None] | None = None,
        logger: logging.Logger | None = None,
        injector: TextInjector | None = None,
        silence_timeout_seconds: float | None = None,
        accessibility_port: AccessibilityPort | None = None,
        on_warning: Callable[[str], None] | None = None,
        feedback_port: FeedbackPort | None = None,
        config_store: ConfigStorePort | None = None,
        on_shutdown: Callable[[], None] | None = None,
        history_store: HistoryStorePort | None = None,
        clipboard_port: ClipboardPort | None = None,
    ) -> None:
        self._api_key = api_key
        self._audio_factory = audio_factory
        self._socket_factory = socket_factory
        self._view = view
        self._session_settings = session_settings
        self._soniox_settings = soniox_settings
        self._on_state_change = on_state_change
        self._shutdown_join_timeout_seconds = shutdown_join_timeout_seconds
        self._dispatch_to_main = dispatch_to_main or _invoke_direct
        self._assembler_factory = assembler_factory
        self._on_error = on_error
        self._logger = logger
        self._injector = injector
        self._silence_timeout_seconds = silence_timeout_seconds
        self._accessibility_port = accessibility_port
        self._on_warning = on_warning
        self._feedback_port = feedback_port
        self._config_store = config_store
        self._on_shutdown = on_shutdown
        self._history_store = history_store
        self._clipboard_port = clipboard_port

        self._lock = threading.Lock()
        self._lifecycle_lock = threading.Lock()
        self._state = SessionState.STOPPED
        self._state_version = 0
        self._active_session: DictationSession | None = None
        self._active_thread: threading.Thread | None = None
        self._active_detector: SilenceDetector | None = None
        self._retiring_threads: set[threading.Thread] = set()
        self._session_chunks: dict[DictationSession, list[str]] = {}
        self._shutting_down = False
        self._session_accessibility_warned = False

    def check_accessibility(self) -> bool:
        """Check Accessibility trust on startup and notify the user if missing."""
        if self._is_accessibility_trusted():
            return True
        self._report_missing_accessibility(_ACCESSIBILITY_INSTRUCTIONS, notify_gui=True)
        return False

    @property
    def state(self) -> SessionState:
        """Return the current session state."""
        with self._lock:
            return self._state

    def open_settings(self) -> SettingsValues:
        """Reload from `ConfigStore` if available and return current Settings values."""
        if self._config_store is None:
            raise RuntimeError("Settings require a configured ConfigStore.")
        self._config_store.reload()
        return snapshot_to_settings_values(self._config_store.current)

    def save_settings(self, form: SettingsFormInput) -> SettingsSaveResult:
        """Validate `form` via `ConfigStore`, persist atomically, and return outcome."""
        return save_settings_form(self._config_store, form, self._logger)

    def cancel_settings(self) -> None:
        """Discard unapplied Settings edits without modifying `ConfigStore`."""
        if self._logger is not None:
            self._logger.debug("Cancelled settings edits without saving")

    def get_recent_history(self, limit: int = HISTORY_VIEWER_LIMIT) -> list[HistoryEntry]:
        """Return up to `limit` newest history entries across persisted disk and memory."""
        if self._history_store is None:
            return []
        return self._history_store.get_recent_history(limit=limit)

    def copy_history_entry(self, text: str) -> bool:
        """Write `text` directly to the configured clipboard port without pasting."""
        if self._clipboard_port is None:
            return False
        try:
            self._clipboard_port.write_text(text)
        except Exception as exc:
            if self._logger is not None:
                self._logger.error(
                    "Failed to copy history entry to pasteboard: %s", one_line(exc)
                )
            return False
        return True

    def start(self) -> None:
        """Open the microphone on this thread and start Soniox dictation in the background."""
        with self._lifecycle_lock:
            self._start_locked()

    def _start_locked(self) -> None:
        with self._lock:
            if self._shutting_down or self._state is not SessionState.STOPPED:
                return

        if self._config_store is not None:
            self._config_store.reload()

        if self._logger is not None:
            self._logger.info("Starting dictation session")
        session_errors: list[str] = []
        dispatch_errors_immediately = True

        def handle_session_error(message: str) -> None:
            if dispatch_errors_immediately:
                self._notify_error(message)
            else:
                session_errors.append(message)

        observed_view = _ObservedTranscriptView(
            inner=self._view,
            logger=self._logger,
            on_error=handle_session_error,
        )

        try:
            audio = self._audio_factory()
            socket = self._socket_factory()
            assembler = self._assembler_factory()
        except Exception as exc:
            observed_view.error(f"Could not initialize session: {one_line(exc)}")
            return

        session_holder: list[DictationSession] = []
        session = DictationSession(
            api_key=self._api_key,
            audio=audio,
            socket=socket,
            view=observed_view,
            session_settings=self._session_settings,
            soniox_settings=self._soniox_settings,
            assembler=assembler,
            on_connected=lambda: self._handle_connected(session_holder[0]),
            on_transcript=lambda update: self._handle_transcript(session_holder[0], update),
        )
        session_holder.append(session)
        timeout_seconds = (
            self._config_store.current.silence_timeout_seconds
            if self._config_store is not None
            else self._silence_timeout_seconds
        )
        detector = (
            SilenceDetector(
                on_timeout=lambda: self._handle_silence_timeout(session, timeout_seconds),
                silence_timeout_seconds=timeout_seconds,
            )
            if timeout_seconds is not None
            else None
        )

        if session.prepare_microphone() is None:
            close_quietly(socket)
            return

        dispatch_errors_immediately = False
        with self._lock:
            if self._shutting_down or self._state is not SessionState.STOPPED:
                close_quietly(audio)
                close_quietly(socket)
                return
            self._state = SessionState.CONNECTING
            self._state_version += 1
            version = self._state_version
            self._active_session = session
            self._active_detector = detector
            self._session_chunks[session] = []
            worker = threading.Thread(
                target=self._run_session,
                args=(session, observed_view, session_errors),
                name="voicemint-session",
                daemon=True,
            )
            self._active_thread = worker
            self._session_accessibility_warned = False

        self._notify_state(SessionState.CONNECTING, version)
        if not self._is_accessibility_trusted():
            self._warn_missing_accessibility(_ACCESSIBILITY_INSTRUCTIONS)
        worker.start()

    def stop(self) -> None:
        """Stop any connecting or listening session idempotently and return to Stopped."""
        with self._lifecycle_lock:
            with self._lock:
                if self._state is SessionState.STOPPED or self._active_session is None:
                    return
                previous_state = self._state
                session, worker, version = self._stop_active_locked()

            if self._logger is not None:
                self._logger.info("Stopping dictation session")
            self._finish_stop(session, worker, version)
            if previous_state is SessionState.LISTENING:
                self._emit_stopped_feedback(_STOPPED_NOTIFICATION)

    def shutdown(self) -> None:
        """Stop any active session, join background threads, and prevent new starts."""
        with self._lifecycle_lock:
            with self._lock:
                already_shutting_down = self._shutting_down
                self._shutting_down = True
                session = self._active_session
                self._retire_active_locked()
                threads_to_join = list(self._retiring_threads)
                had_active = self._state is not SessionState.STOPPED
                if had_active:
                    self._state = SessionState.STOPPED
                    self._state_version += 1
                version = self._state_version

            if self._logger is not None:
                self._logger.info("Shutting down dictation controller")
            if session is not None:
                session.stop()
            current = threading.current_thread()
            for thread in threads_to_join:
                if thread is not current:
                    thread.join(timeout=self._shutdown_join_timeout_seconds)
            self._flush_injector()
            self._flush_remaining_session_history()
            if not already_shutting_down:
                if self._history_store is not None:
                    self._history_store.close()
                if self._on_shutdown is not None:
                    self._on_shutdown()
            if had_active:
                self._notify_state(SessionState.STOPPED, version)

    def _stop_active_locked(self) -> tuple[DictationSession, threading.Thread | None, int]:
        assert self._active_session is not None
        session = self._active_session
        worker = self._active_thread
        self._retire_active_locked()
        self._state = SessionState.STOPPED
        self._state_version += 1
        return session, worker, self._state_version

    def _retire_active_locked(self) -> None:
        self._cancel_active_detector_locked()
        if self._active_thread is not None:
            self._retiring_threads.add(self._active_thread)
        self._active_session = None
        self._active_thread = None

    def _cancel_active_detector_locked(self) -> None:
        if self._active_detector is not None:
            self._active_detector.cancel()
            self._active_detector = None

    def _finish_stop(
        self,
        session: DictationSession,
        worker: threading.Thread | None,
        version: int,
        *,
        notice: str | None = None,
    ) -> None:
        session.stop()
        current = threading.current_thread()
        if worker is not None and worker is not current:
            worker.join(timeout=self._shutdown_join_timeout_seconds)
        self._flush_injector()
        self._record_session_history(session)
        if notice is not None:
            self._view.notice(notice)
        self._notify_state(SessionState.STOPPED, version)

    def _handle_silence_timeout(
        self,
        session: DictationSession,
        timeout_seconds: float,
    ) -> None:
        with self._lifecycle_lock:
            with self._lock:
                if (
                    self._shutting_down
                    or self._active_session is not session
                    or self._state is not SessionState.LISTENING
                ):
                    return
                stopped_session, worker, version = self._stop_active_locked()

            if self._logger is not None:
                self._logger.info(
                    "Silence timeout reached after %gs; stopping dictation session",
                    timeout_seconds,
                )
            notice = f"Silence timeout reached ({timeout_seconds:g}s). Dictation stopped."
            self._finish_stop(stopped_session, worker, version, notice=notice)
            self._emit_stopped_feedback(notice)

    def _handle_transcript(
        self,
        session: DictationSession,
        update: TranscriptUpdate,
    ) -> None:
        with self._lock:
            detector = self._active_detector if self._active_session is session else None
        if detector is not None:
            detector.reset()
        if update.is_final:
            cleaned = update.text.strip()
            if cleaned:
                with self._lock:
                    chunks = self._session_chunks.get(session)
                    if chunks is not None:
                        chunks.append(cleaned)
            self._run_injector("injection", lambda inj: inj.inject(update.text))

    def _record_session_history(self, session: DictationSession) -> None:
        with self._lock:
            chunks = self._session_chunks.pop(session, None)
        self._submit_history_chunks(chunks)

    def _flush_remaining_session_history(self) -> None:
        with self._lock:
            pending_lists = list(self._session_chunks.values())
            self._session_chunks.clear()
        for chunks in pending_lists:
            self._submit_history_chunks(chunks)

    def _submit_history_chunks(self, chunks: list[str] | None) -> None:
        if self._history_store is None or not chunks:
            return
        combined = " ".join(chunk for chunk in chunks if chunk)
        if combined:
            self._history_store.record_session(combined)

    def _flush_injector(self) -> None:
        self._run_injector("flush", lambda inj: inj.flush())

    def _run_injector(self, action: str, fn: Callable[[TextInjector], bool]) -> None:
        if self._injector is None:
            return
        try:
            succeeded = fn(self._injector)
        except Exception as exc:
            if self._logger is not None:
                self._logger.error("Unexpected clipboard %s error: %s", action, one_line(exc))
            return
        if succeeded:
            return
        if not self._is_accessibility_trusted():
            self._warn_missing_accessibility(_ACCESSIBILITY_PASTE_FAILED_MESSAGE)
            return
        if self._logger is not None:
            self._logger.error("Clipboard %s failed", action)

    def _handle_connected(self, session: DictationSession) -> None:
        with self._lock:
            if self._active_session is not session or self._state is not SessionState.CONNECTING:
                return
            self._state = SessionState.LISTENING
            self._state_version += 1
            version = self._state_version
            if self._active_detector is not None:
                self._active_detector.start()

        if self._logger is not None:
            self._logger.info("Dictation session entered listening state")
        self._notify_state(SessionState.LISTENING, version)
        self._emit_listening_feedback()

    def _run_session(
        self,
        session: DictationSession,
        observed_view: _ObservedTranscriptView,
        session_errors: list[str],
    ) -> None:
        try:
            session.run()
        except Exception as exc:
            observed_view.error(f"Unexpected dictation error: {one_line(exc)}")
        finally:
            self._flush_injector()
            self._record_session_history(session)
            should_notify = False
            shutting_down = False
            previous_state: SessionState | None = None
            version = 0
            current = threading.current_thread()
            with self._lock:
                self._retiring_threads.discard(current)
                if self._active_thread is current:
                    self._active_thread = None
                if self._active_session is session:
                    self._active_session = None
                    self._cancel_active_detector_locked()
                    if self._state is not SessionState.STOPPED:
                        previous_state = self._state
                        self._state = SessionState.STOPPED
                        self._state_version += 1
                        version = self._state_version
                        should_notify = True
                shutting_down = self._shutting_down
            if should_notify:
                if self._logger is not None:
                    self._logger.info("Dictation session stopped")
                self._notify_state(SessionState.STOPPED, version)
                if not shutting_down:
                    if session_errors:
                        self._notify_error(session_errors[0])
                    if previous_state is SessionState.LISTENING:
                        stop_message = (
                            f"Dictation stopped: {session_errors[0]}"
                            if session_errors
                            else _STOPPED_NOTIFICATION
                        )
                        self._emit_stopped_feedback(stop_message)

    def _notify_state(self, state: SessionState, version: int) -> None:
        def apply() -> None:
            with self._lock:
                if self._state_version != version:
                    return
            self._on_state_change(state)

        self._dispatch_to_main(apply)

    def _is_accessibility_trusted(self) -> bool:
        if self._accessibility_port is None:
            return True
        return self._accessibility_port.is_accessibility_trusted()

    def _warn_missing_accessibility(self, message: str) -> None:
        with self._lock:
            already_alerted = self._session_accessibility_warned
            self._session_accessibility_warned = True
        self._report_missing_accessibility(message, notify_gui=not already_alerted)

    def _report_missing_accessibility(self, message: str, *, notify_gui: bool) -> None:
        if self._logger is not None:
            self._logger.warning("%s", message)
        self._view.warning(message)
        if notify_gui:
            self._notify_warning(message)

    def _notify_error(self, message: str) -> None:
        self._notify_callback(self._on_error, message)

    def _notify_warning(self, message: str) -> None:
        self._notify_callback(self._on_warning, message)

    def _notify_callback(
        self,
        callback: Callable[[str], None] | None,
        message: str,
    ) -> None:
        if callback is None:
            return

        def apply() -> None:
            with self._lock:
                if self._shutting_down:
                    return
            callback(message)

        self._dispatch_to_main(apply)

    def _emit_listening_feedback(self) -> None:
        self._emit_feedback(
            kind="listening",
            play_chime=lambda port: port.play_start_chime(),
            message=_LISTENING_NOTIFICATION,
        )

    def _emit_stopped_feedback(self, message: str) -> None:
        self._emit_feedback(
            kind="stop",
            play_chime=lambda port: port.play_stop_chime(),
            message=message,
        )

    def _emit_feedback(
        self,
        *,
        kind: str,
        play_chime: Callable[[FeedbackPort], None],
        message: str,
    ) -> None:
        self._call_feedback(f"{kind} chime", play_chime)
        self._call_feedback(
            f"{kind} notification",
            lambda port: port.send_notification(_NOTIFICATION_TITLE, message),
        )

    def _call_feedback(self, action: str, fn: Callable[[FeedbackPort], None]) -> None:
        if self._feedback_port is None:
            return
        try:
            fn(self._feedback_port)
        except Exception as exc:
            if self._logger is not None:
                self._logger.warning("Feedback %s failed: %s", action, one_line(exc))


def _invoke_direct(fn: Callable[[], None]) -> None:
    fn()
