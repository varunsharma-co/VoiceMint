"""Dictation session: the behavioral boundary between the view and the ports."""

import json
import threading
from collections.abc import Callable

from utils import close_quietly, one_line

from .ports import AudioSource, MicrophoneOpenError, SessionSettings, TranscriptView
from .providers import (
    ByteSocket,
    SonioxSettings,
    TranscriptAssembler,
    TranscriptUpdate,
    build_soniox_handshake,
    parse_soniox_message,
)


class DictationSession:
    """Stream the audio port to the socket port and write the live transcript."""

    def __init__(
        self,
        api_key: str,
        audio: AudioSource,
        socket: ByteSocket,
        view: TranscriptView,
        session_settings: SessionSettings,
        soniox_settings: SonioxSettings,
        assembler: TranscriptAssembler,
        on_connected: Callable[[], None] | None = None,
        on_transcript: Callable[[TranscriptUpdate], None] | None = None,
        preopened_device: str | None = None,
    ) -> None:
        self._api_key = api_key
        self._audio = audio
        self._socket = socket
        self._view = view
        self._session_settings = session_settings
        self._soniox_settings = soniox_settings
        self._assembler = assembler
        self._on_connected = on_connected
        self._on_transcript = on_transcript
        self._preopened_device = preopened_device
        self._stop = threading.Event()
        self._lifecycle_lock = threading.Lock()
        self._sender: threading.Thread | None = None
        self._send_failed = threading.Event()
        self._send_error: BaseException | None = None

    def stop(self) -> None:
        """Stop the session idempotently, closing ports and joining the audio worker."""
        # Stop before closing. The close unblocks an in-flight send, and that
        # send then fails. `run` (or the caller) has chosen its exit path;
        # `close_quietly` ensures cleanup errors cannot discard that return.
        with self._lifecycle_lock:
            self._stop.set()
            sender = self._sender
        close_quietly(self._audio)
        close_quietly(self._socket)
        if sender is not None and sender is not threading.current_thread():
            sender.join(timeout=self._session_settings.sender_join_timeout_seconds)

    def run(self) -> int:
        """Connect, send the Soniox config, then open the microphone on this thread.

        Returns 0 when the user stops the session or Soniox finishes it, and 1
        when setup or the connection fails. The caller runs this on the main thread.
        """
        try:
            setup = self._connect_and_open()
            if isinstance(setup, int):
                return setup

            self._view.listening(setup)
            with self._lifecycle_lock:
                if self._stop.is_set():
                    return 0
                sender = threading.Thread(
                    target=self._send_audio,
                    name="voicemint-audio",
                    daemon=True,
                )
                self._sender = sender
                sender.start()
            if not self._stop.is_set() and self._on_connected is not None:
                self._on_connected()
            while not self._stop.is_set():
                send_exit = self._send_failure_exit_code()
                if send_exit is not None:
                    return send_exit
                self._report_audio_warnings()
                try:
                    incoming = self._socket.receive_text(
                        self._session_settings.receive_timeout_seconds
                    )
                except Exception as exc:
                    send_exit = self._send_failure_exit_code()
                    if send_exit is not None:
                        return send_exit
                    if self._stop.is_set():
                        self._view.end_partial_line()
                        return 0
                    self._view.error(f"Soniox connection closed: {one_line(exc)}")
                    return 1
                if not incoming:
                    continue
                outcome = self._on_message(incoming)
                if outcome is not None:
                    return outcome
            self._view.end_partial_line()
        except KeyboardInterrupt:
            send_exit = self._send_failure_exit_code()
            if send_exit is not None:
                return send_exit
            self._view.end_partial_line()
            return 0
        finally:
            self.stop()
        return 0

    def prepare_microphone(self) -> str | None:
        """Validate configuration and open the microphone on the caller's thread.

        Returns the opened device name on success, or None after reporting the
        setup error and closing the audio port.
        """
        if not self._validate_api_key():
            return None
        device_name = self._open_audio()
        if device_name is None:
            close_quietly(self._audio)
            return None
        self._preopened_device = device_name
        return device_name

    def _validate_api_key(self) -> bool:
        if self._api_key.strip() == "":
            self._view.error("SONIOX_API_KEY is missing.")
            return False
        return True

    def _open_audio(self) -> str | None:
        try:
            return self._audio.open()
        except MicrophoneOpenError as exc:
            if not self._stop.is_set():
                self._view.error(
                    f"Could not open {exc.device_name}: {one_line(exc.portaudio_error)}"
                )
            return None
        except Exception as exc:
            if not self._stop.is_set():
                self._view.error(f"Could not open microphone: {one_line(exc)}")
            return None

    def _connect_and_open(self) -> str | int:
        if self._stop.is_set():
            return 0
        if not self._validate_api_key():
            return 1

        try:
            self._socket.connect()
            if not self._stop.is_set():
                handshake = build_soniox_handshake(self._api_key, self._soniox_settings)
                self._socket.send_text(json.dumps(handshake))
        except Exception as exc:
            if self._stop.is_set():
                return 0
            self._view.error(f"Could not reach Soniox: {one_line(exc)}")
            return 1
        if self._stop.is_set():
            return 0

        if self._preopened_device is not None:
            device_name: str | None = self._preopened_device
        else:
            device_name = self._open_audio()
            if device_name is None:
                return 0 if self._stop.is_set() else 1
        return 0 if self._stop.is_set() else device_name

    def _on_message(self, raw: str) -> int | None:
        message = parse_soniox_message(raw)
        if message is None:
            return None
        if message.error_code is not None:
            self._view.error(
                f"Soniox error {message.error_code}: {one_line(message.error_message)}"
            )
            return 1
        update = self._assembler.apply(message)
        if update is not None:
            if update.is_final:
                self._view.final_utterance(update.text)
            else:
                self._view.partial_line(update.text)
            if self._on_transcript is not None:
                self._on_transcript(update)
        if message.finished:
            self._view.end_partial_line()
            return 0
        return None

    def _send_audio(self) -> None:
        while not self._stop.is_set():
            chunk = self._audio.read(self._session_settings.send_poll_timeout_seconds)
            if not chunk:
                continue
            try:
                self._socket.send_bytes(chunk)
            except Exception as exc:
                # A close this session already started can fail the in-flight send.
                if self._stop.is_set():
                    return
                self._send_error = exc
                self._send_failed.set()
                return

    def _report_audio_warnings(self) -> None:
        """Print each pending status warning and put the open transcript line back."""
        while True:
            raw = self._audio.take_warning()
            if not raw:
                return
            warning = one_line(raw)
            if not warning:
                continue
            self._view.warning(warning)

    def _send_failure_exit_code(self) -> int | None:
        """1 after printing the upload error, or None while the upload is healthy."""
        if not self._send_failed.is_set():
            return None
        detail = one_line(self._send_error) if self._send_error is not None else ""
        self._view.error(f"Could not send audio to Soniox: {detail}")
        return 1
