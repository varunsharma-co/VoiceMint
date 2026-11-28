"""Dictation session: the behavioral boundary between the view and the ports."""

import json
import threading

from utils import close_quietly, one_line

from .ports import AudioSource, MicrophoneOpenError, SessionSettings, TranscriptView
from .providers import (
    ByteSocket,
    SonioxSettings,
    TranscriptAssembler,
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
    ) -> None:
        self._api_key = api_key
        self._audio = audio
        self._socket = socket
        self._view = view
        self._session_settings = session_settings
        self._soniox_settings = soniox_settings
        self._assembler = assembler
        self._stop = threading.Event()
        self._send_failed = threading.Event()
        self._send_error: BaseException | None = None

    def run(self) -> int:
        """Connect, send the Soniox config, then open the microphone on this thread.

        Returns 0 when the user stops the session or Soniox finishes it, and 1
        when setup or the connection fails. The caller runs this on the main thread.
        """
        if self._api_key.strip() == "":
            self._view.error("SONIOX_API_KEY is missing.")
            return 1

        sender: threading.Thread | None = None
        try:
            try:
                self._socket.connect()
                handshake = build_soniox_handshake(self._api_key, self._soniox_settings)
                self._socket.send_text(json.dumps(handshake))
            except Exception as exc:
                self._view.error(f"Could not reach Soniox: {one_line(exc)}")
                return 1

            try:
                device_name = self._audio.open()
            except MicrophoneOpenError as exc:
                self._view.error(
                    f"Could not open {exc.device_name}: {one_line(exc.portaudio_error)}"
                )
                return 1

            self._view.listening(device_name)
            sender = threading.Thread(
                target=self._send_audio,
                name="voicemint-audio",
                daemon=True,
            )
            sender.start()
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
                    self._view.error(f"Soniox connection closed: {one_line(exc)}")
                    return 1
                if not incoming:
                    continue
                outcome = self._on_message(incoming)
                if outcome is not None:
                    return outcome
        except KeyboardInterrupt:
            send_exit = self._send_failure_exit_code()
            if send_exit is not None:
                return send_exit
            self._view.end_partial_line()
            return 0
        finally:
            self._shutdown(sender)
        return 0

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

    def _shutdown(self, sender: threading.Thread | None) -> None:
        # Stop before closing. The close unblocks an in-flight send, and that
        # send then fails. `run` has already chosen its exit code; an exception
        # from `close` would discard that return.
        self._stop.set()
        close_quietly(self._audio)
        close_quietly(self._socket)
        if sender is not None:
            sender.join(timeout=self._session_settings.sender_join_timeout_seconds)
