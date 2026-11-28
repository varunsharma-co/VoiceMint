"""GUI-agnostic session coordinator managing dictation states and main-thread UI updates."""

import logging
import threading
from collections.abc import Callable
from enum import StrEnum

from stt import (
    AudioSource,
    ByteSocket,
    DictationSession,
    SessionSettings,
    SonioxSettings,
    TokenAssembler,
    TranscriptAssembler,
    TranscriptUpdate,
    TranscriptView,
)
from text_injection import TextInjector
from utils import close_quietly, one_line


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

        self._lock = threading.Lock()
        self._state = SessionState.STOPPED
        self._state_version = 0
        self._active_session: DictationSession | None = None
        self._active_thread: threading.Thread | None = None
        self._retiring_threads: set[threading.Thread] = set()
        self._shutting_down = False

    @property
    def state(self) -> SessionState:
        """Return the current session state."""
        with self._lock:
            return self._state

    def start(self) -> None:
        """Open the microphone on this thread and start Soniox dictation in the background."""
        with self._lock:
            if self._shutting_down or self._state is not SessionState.STOPPED:
                return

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
            on_transcript=self._handle_transcript,
        )
        session_holder.append(session)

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
            worker = threading.Thread(
                target=self._run_session,
                args=(session, observed_view, session_errors),
                name="voicemint-session",
                daemon=True,
            )
            self._active_thread = worker

        self._notify_state(SessionState.CONNECTING, version)
        worker.start()

    def stop(self) -> None:
        """Stop any connecting or listening session idempotently and return to Stopped."""
        with self._lock:
            if self._state is SessionState.STOPPED or self._active_session is None:
                return
            session = self._active_session
            worker = self._active_thread
            self._active_session = None
            self._active_thread = None
            if worker is not None:
                self._retiring_threads.add(worker)
            self._state = SessionState.STOPPED
            self._state_version += 1
            version = self._state_version

        if self._logger is not None:
            self._logger.info("Stopping dictation session")
        session.stop()
        current = threading.current_thread()
        if worker is not None and worker is not current:
            worker.join(timeout=self._shutdown_join_timeout_seconds)
        self._flush_injector()
        self._notify_state(SessionState.STOPPED, version)

    def shutdown(self) -> None:
        """Stop any active session, join background threads, and prevent new starts."""
        with self._lock:
            self._shutting_down = True
            session = self._active_session
            worker = self._active_thread
            self._active_session = None
            self._active_thread = None
            if worker is not None:
                self._retiring_threads.add(worker)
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
        if had_active:
            self._notify_state(SessionState.STOPPED, version)

    def _handle_transcript(self, update: TranscriptUpdate) -> None:
        if update.is_final:
            self._run_injector("injection", lambda inj: inj.inject(update.text))

    def _flush_injector(self) -> None:
        self._run_injector("flush", lambda inj: inj.flush())

    def _run_injector(self, action: str, fn: Callable[[TextInjector], object]) -> None:
        if self._injector is None:
            return
        try:
            fn(self._injector)
        except Exception as exc:
            if self._logger is not None:
                self._logger.error("Unexpected clipboard %s error: %s", action, one_line(exc))

    def _handle_connected(self, session: DictationSession) -> None:
        with self._lock:
            if self._active_session is not session or self._state is not SessionState.CONNECTING:
                return
            self._state = SessionState.LISTENING
            self._state_version += 1
            version = self._state_version

        if self._logger is not None:
            self._logger.info("Dictation session entered listening state")
        self._notify_state(SessionState.LISTENING, version)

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
            should_notify = False
            shutting_down = False
            version = 0
            current = threading.current_thread()
            with self._lock:
                self._retiring_threads.discard(current)
                if self._active_thread is current:
                    self._active_thread = None
                if self._active_session is session:
                    self._active_session = None
                    if self._state is not SessionState.STOPPED:
                        self._state = SessionState.STOPPED
                        self._state_version += 1
                        version = self._state_version
                        should_notify = True
                shutting_down = self._shutting_down
            if should_notify:
                if self._logger is not None:
                    self._logger.info("Dictation session stopped")
                self._notify_state(SessionState.STOPPED, version)
                if not shutting_down and session_errors:
                    self._notify_error(session_errors[0])

    def _notify_state(self, state: SessionState, version: int) -> None:
        def apply() -> None:
            with self._lock:
                if self._state_version != version:
                    return
            self._on_state_change(state)

        self._dispatch_to_main(apply)

    def _notify_error(self, message: str) -> None:
        if self._on_error is None:
            return
        callback = self._on_error

        def apply() -> None:
            with self._lock:
                if self._shutting_down:
                    return
            callback(message)

        self._dispatch_to_main(apply)


def _invoke_direct(fn: Callable[[], None]) -> None:
    fn()
