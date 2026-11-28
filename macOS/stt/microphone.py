"""Default-input port. Captures 16 kHz mono 16-bit PCM and nothing else."""

import queue
import threading
from typing import Any

import numpy as np
import sounddevice as sd
from numpy.typing import NDArray

from utils import close_quietly

from .ports import AudioSettings, MicrophoneOpenError


class DefaultMicrophone:
    """System default input. Open it on the main thread so macOS can show the permission dialog."""

    def __init__(self, settings: AudioSettings) -> None:
        self._settings = settings
        # Unbounded: a brief send stall must not drop blocks already captured.
        self._chunks: queue.Queue[bytes] = queue.Queue()
        self._warnings: queue.Queue[str] = queue.Queue()
        self._lock = threading.Lock()
        self._stream: sd.InputStream | None = None
        self._running = False
        self._closed = False

    def open(self) -> str:
        """Open the default microphone stream on the main thread and return its device name."""
        if threading.current_thread() is not threading.main_thread():
            raise RuntimeError("The default microphone must be opened on the main thread.")

        with self._lock:
            self._closed = False
            self._running = True
        self._discard_pending()
        device_name = "default input"
        try:
            device_name = _default_input_name()
            stream = sd.InputStream(
                samplerate=self._settings.sample_rate,
                channels=self._settings.channels,
                dtype="int16",
                blocksize=self._settings.frames_per_block,
                callback=self._on_audio,
            )
            with self._lock:
                if self._closed:
                    close_quietly(stream)
                    raise RuntimeError("Microphone closed while opening.")
                self._stream = stream
            stream.start()
            opened_name = str(sd.query_devices(stream.device)["name"])
        except Exception as exc:
            self.close()
            raise MicrophoneOpenError(device_name, str(exc)) from exc
        return opened_name

    def take_warning(self) -> str | None:
        """Pop the next queued PortAudio status warning, or return None."""
        try:
            return self._warnings.get_nowait()
        except queue.Empty:
            return None

    def _discard_pending(self) -> None:
        _drain(self._chunks)
        _drain(self._warnings)

    def read(self, timeout: float) -> bytes | None:
        """Wait up to `timeout` seconds for the next captured PCM block."""
        try:
            return self._chunks.get(timeout=timeout)
        except queue.Empty:
            return None

    def close(self) -> None:
        """Abort and close the active input stream idempotently."""
        with self._lock:
            self._closed = True
            self._running = False
            stream = self._stream
            self._stream = None
        if stream is None:
            return
        # Abort releases the device immediately so a later run can open it.
        # stop() would wait out the current input buffer first.
        try:
            stream.abort()
        except Exception:
            pass
        close_quietly(stream)

    def _on_audio(
        self,
        indata: NDArray[np.int16],
        _frames: int,
        _time_info: Any,
        status: sd.CallbackFlags,
    ) -> None:
        # Native int16 on Apple Silicon is already little-endian pcm_s16le.
        # tobytes() copies the block; PortAudio reuses the buffer after return.
        if not self._running:
            return
        if status:
            self._warnings.put(str(status))
        self._chunks.put(indata.tobytes())


def _drain(pending: queue.Queue[Any]) -> None:
    while True:
        try:
            pending.get_nowait()
        except queue.Empty:
            return


def _default_input_name() -> str:
    info = sd.query_devices(kind="input")
    name = info["name"] if isinstance(info, dict) else ""
    if isinstance(name, str) and name.strip():
        return name
    return "default input"
