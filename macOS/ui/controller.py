"""GUI-agnostic session coordinator managing dictation states and main-thread UI updates."""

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
    TranscriptView,
)
from utils import close_quietly, one_line


class SessionState(StrEnum):
    """Observable lifecycle states of a dictation session."""

    STOPPED = "stopped"
    CONNECTING = "connecting"
    LISTENING = "listening"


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

        try:
            audio = self._audio_factory()
            socket = self._socket_factory()
            assembler = self._assembler_factory()
        except Exception as exc:
            self._view.error(f"Could not initialize session: {one_line(exc)}")
            return

        session_holder: list[DictationSession] = []
        session = DictationSession(
            api_key=self._api_key,
            audio=audio,
            socket=socket,
            view=self._view,
            session_settings=self._session_settings,
            soniox_settings=self._soniox_settings,
            assembler=assembler,
            on_connected=lambda: self._handle_connected(session_holder[0]),
        )
        session_holder.append(session)

        if session.prepare_microphone() is None:
            close_quietly(socket)
            return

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
                args=(session,),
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

        session.stop()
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

        if session is not None:
            session.stop()
        if had_active:
            self._notify_state(SessionState.STOPPED, version)
        current = threading.current_thread()
        for thread in threads_to_join:
            if thread is not current:
                thread.join(timeout=self._shutdown_join_timeout_seconds)

    def _handle_connected(self, session: DictationSession) -> None:
        with self._lock:
            if self._active_session is not session or self._state is not SessionState.CONNECTING:
                return
            self._state = SessionState.LISTENING
            self._state_version += 1
            version = self._state_version

        self._notify_state(SessionState.LISTENING, version)

    def _run_session(self, session: DictationSession) -> None:
        try:
            session.run()
        finally:
            should_notify = False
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
            if should_notify:
                self._notify_state(SessionState.STOPPED, version)

    def _notify_state(self, state: SessionState, version: int) -> None:
        def apply() -> None:
            with self._lock:
                if self._state_version != version:
                    return
            self._on_state_change(state)

        self._dispatch_to_main(apply)


def _invoke_direct(fn: Callable[[], None]) -> None:
    fn()
