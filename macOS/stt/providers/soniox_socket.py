"""Soniox WebSocket transport adapter. The socket is a dumb byte transport."""

from websockets.sync.client import ClientConnection, connect

from utils import close_quietly

from .soniox_protocol import SonioxSettings


class SonioxSocket:
    """Sync WebSocket to Soniox. Close does not send an end-of-audio frame."""

    def __init__(self, settings: SonioxSettings) -> None:
        self._settings = settings
        self._ws: ClientConnection | None = None
        self._closed = False

    def connect(self) -> None:
        """Open the WebSocket connection to Soniox."""
        self._closed = False
        self._ws = connect(
            self._settings.websocket_url,
            ping_interval=self._settings.ping_interval_seconds,
            ping_timeout=self._settings.ping_timeout_seconds,
        )

    def send_text(self, text: str) -> None:
        """Send a UTF-8 text frame over the active socket."""
        self._connection().send(text)

    def send_bytes(self, data: bytes) -> None:
        """Send a binary PCM frame over the active socket."""
        self._connection().send(data)

    def receive_text(self, timeout: float) -> str | None:
        """Receive the next text frame within `timeout` seconds, or None on timeout."""
        try:
            message = self._connection().recv(timeout=timeout)
        except TimeoutError:
            return None
        if isinstance(message, bytes):
            return message.decode("utf-8")
        return message

    def close(self) -> None:
        """Close the underlying WebSocket idempotently."""
        if self._closed:
            return
        self._closed = True
        ws = self._ws
        self._ws = None
        if ws is None:
            return
        # WebSocket close only. No empty text frame and no end-of-audio frame.
        close_quietly(ws)

    def _connection(self) -> ClientConnection:
        if self._ws is None:
            raise ConnectionError("Soniox socket is not connected.")
        return self._ws
