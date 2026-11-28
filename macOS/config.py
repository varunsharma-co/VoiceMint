"""Central configuration, defaults, active providers, validated store, and `.env` secret loading."""

import json
import logging
import os
import tempfile
import threading
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal

from dotenv import load_dotenv
from pydantic import BaseModel, ConfigDict, Field, StrictInt, ValidationError, field_validator

from utils import AppPaths, one_line, resolve_app_paths

APP_DIR: Path = Path(__file__).resolve().parent

CONFIG_FILE_NAME: str = "config.json"
HISTORY_FILE_NAME: str = "history.json"
LOG_DIR_NAME: str = "logs"
LOG_FILE_NAME: str = "VoiceMint_Logs"
ASSETS_DIR_NAME: str = "assets"
START_CHIME_FILE_NAME: str = "start.wav"
STOP_CHIME_FILE_NAME: str = "stop.wav"
LOG_KEEP_DAYS: int = 7
APP_LOGGER_NAME: str = "voicemint"
LOG_FORMAT: str = "%(asctime)s [%(levelname)s] %(name)s: %(message)s"

AUDIO_PROVIDER: str = "sounddevice"
ActiveSttProvider = Literal["soniox"]
ActiveInjectionMethod = Literal["clipboard"]
STT_PROVIDER: ActiveSttProvider = "soniox"
INJECTION_METHOD: ActiveInjectionMethod = "clipboard"

SAMPLE_RATE: int = 16_000
CHANNELS: int = 1
BLOCK_DURATION_SECONDS: float = 0.1
FRAMES_PER_BLOCK: int = int(SAMPLE_RATE * BLOCK_DURATION_SECONDS)

SONIOX_WEBSOCKET_URL: str = "wss://stt-rt.soniox.com/transcribe-websocket"
SONIOX_MODEL: str = "stt-rt-v5"
LANGUAGE_HINTS: tuple[str, ...] = ("en",)
LANGUAGE_HINTS_STRICT: bool = True
ENABLE_LANGUAGE_IDENTIFICATION: bool = False
ENABLE_SPEAKER_DIARIZATION: bool = False
ENABLE_ENDPOINT_DETECTION: bool = True
MAX_ENDPOINT_DELAY_MS: int = 1000
AUDIO_FORMAT: str = "pcm_s16le"
PING_INTERVAL_SECONDS: int = 20
PING_TIMEOUT_SECONDS: int = 30

RECEIVE_TIMEOUT_SECONDS: float = 1.0
SEND_POLL_TIMEOUT_SECONDS: float = 0.1
SENDER_JOIN_TIMEOUT_SECONDS: float = 1.5
SHUTDOWN_JOIN_TIMEOUT_SECONDS: float = 2.0
SIGNAL_POLL_INTERVAL_SECONDS: float = 0.15
SILENCE_TIMEOUT_SECONDS: float = 45.0

WINDOW_WIDTH: int = 280
WINDOW_HEIGHT: int = 300

IDEAL_FLUSH_WORD_COUNT: int = 8
FAILSAFE_FLUSH_MULTIPLIER: float = 1.6
CLIPBOARD_RESTORE_DELAY_SEC: float = 0.5
MAX_HISTORY_MESSAGES: int = 5
HISTORY_SAVE_INTERVAL_MINUTES: float = 60.0
NOTIFICATION_TIMEOUT_SECONDS: float = 5.0


class PersistedConfig(BaseModel):
    """Validated non-secret user configuration persisted in `config.json`."""

    model_config = ConfigDict(extra="ignore", frozen=True, allow_inf_nan=False)

    active_stt_provider: ActiveSttProvider = STT_PROVIDER
    active_injection_method: ActiveInjectionMethod = INJECTION_METHOD
    silence_timeout_seconds: float = Field(default=SILENCE_TIMEOUT_SECONDS, gt=0.0)
    max_history_messages: StrictInt = Field(default=MAX_HISTORY_MESSAGES, gt=0)
    history_save_interval_minutes: float = Field(
        default=HISTORY_SAVE_INTERVAL_MINUTES, gt=0.0
    )
    ideal_flush_word_count: StrictInt = Field(default=IDEAL_FLUSH_WORD_COUNT, gt=0)
    failsafe_flush_multiplier: float = Field(default=FAILSAFE_FLUSH_MULTIPLIER, ge=1.0)
    clipboard_restore_delay_sec: float = Field(
        default=CLIPBOARD_RESTORE_DELAY_SEC, ge=0.0
    )
    log_keep_days: StrictInt = Field(default=LOG_KEEP_DAYS, gt=0)

    @field_validator(
        "silence_timeout_seconds",
        "max_history_messages",
        "history_save_interval_minutes",
        "ideal_flush_word_count",
        "failsafe_flush_multiplier",
        "clipboard_restore_delay_sec",
        "log_keep_days",
        mode="before",
    )
    @classmethod
    def _reject_booleans(cls, value: object) -> object:
        if isinstance(value, bool):
            raise ValueError("Boolean values are not valid for numeric settings")
        return value


@dataclass(frozen=True)
class AppConfig:
    """Immutable snapshot of application settings and loaded secrets."""

    audio_provider: str
    active_stt_provider: ActiveSttProvider
    active_injection_method: ActiveInjectionMethod
    soniox_api_key: str = field(repr=False)
    sample_rate: int
    channels: int
    frames_per_block: int
    soniox_websocket_url: str
    soniox_model: str
    language_hints: tuple[str, ...]
    language_hints_strict: bool
    enable_language_identification: bool
    enable_speaker_diarization: bool
    enable_endpoint_detection: bool
    max_endpoint_delay_ms: int
    audio_format: str
    ping_interval_seconds: int
    ping_timeout_seconds: int
    receive_timeout_seconds: float
    send_poll_timeout_seconds: float
    sender_join_timeout_seconds: float
    shutdown_join_timeout_seconds: float
    signal_poll_interval_seconds: float
    silence_timeout_seconds: float
    max_history_messages: int
    history_save_interval_minutes: float
    window_width: int
    window_height: int
    ideal_flush_word_count: int
    failsafe_flush_multiplier: float
    clipboard_restore_delay_sec: float
    notification_timeout_seconds: float
    log_keep_days: int
    app_logger_name: str
    log_format: str
    paths: AppPaths


def _resolve_paths_for_dir(app_dir: Path) -> AppPaths:
    return resolve_app_paths(
        app_dir,
        log_dir_name=LOG_DIR_NAME,
        log_file_name=LOG_FILE_NAME,
        config_file_name=CONFIG_FILE_NAME,
        history_file_name=HISTORY_FILE_NAME,
        assets_dir_name=ASSETS_DIR_NAME,
        start_chime_file_name=START_CHIME_FILE_NAME,
        stop_chime_file_name=STOP_CHIME_FILE_NAME,
    )


def _build_app_config(
    persisted: PersistedConfig,
    *,
    soniox_api_key: str,
    paths: AppPaths,
) -> AppConfig:
    return AppConfig(
        audio_provider=AUDIO_PROVIDER,
        active_stt_provider=persisted.active_stt_provider,
        active_injection_method=persisted.active_injection_method,
        soniox_api_key=soniox_api_key,
        sample_rate=SAMPLE_RATE,
        channels=CHANNELS,
        frames_per_block=FRAMES_PER_BLOCK,
        soniox_websocket_url=SONIOX_WEBSOCKET_URL,
        soniox_model=SONIOX_MODEL,
        language_hints=LANGUAGE_HINTS,
        language_hints_strict=LANGUAGE_HINTS_STRICT,
        enable_language_identification=ENABLE_LANGUAGE_IDENTIFICATION,
        enable_speaker_diarization=ENABLE_SPEAKER_DIARIZATION,
        enable_endpoint_detection=ENABLE_ENDPOINT_DETECTION,
        max_endpoint_delay_ms=MAX_ENDPOINT_DELAY_MS,
        audio_format=AUDIO_FORMAT,
        ping_interval_seconds=PING_INTERVAL_SECONDS,
        ping_timeout_seconds=PING_TIMEOUT_SECONDS,
        receive_timeout_seconds=RECEIVE_TIMEOUT_SECONDS,
        send_poll_timeout_seconds=SEND_POLL_TIMEOUT_SECONDS,
        sender_join_timeout_seconds=SENDER_JOIN_TIMEOUT_SECONDS,
        shutdown_join_timeout_seconds=SHUTDOWN_JOIN_TIMEOUT_SECONDS,
        signal_poll_interval_seconds=SIGNAL_POLL_INTERVAL_SECONDS,
        silence_timeout_seconds=persisted.silence_timeout_seconds,
        max_history_messages=persisted.max_history_messages,
        history_save_interval_minutes=persisted.history_save_interval_minutes,
        window_width=WINDOW_WIDTH,
        window_height=WINDOW_HEIGHT,
        ideal_flush_word_count=persisted.ideal_flush_word_count,
        failsafe_flush_multiplier=persisted.failsafe_flush_multiplier,
        clipboard_restore_delay_sec=persisted.clipboard_restore_delay_sec,
        notification_timeout_seconds=NOTIFICATION_TIMEOUT_SECONDS,
        log_keep_days=persisted.log_keep_days,
        app_logger_name=APP_LOGGER_NAME,
        log_format=LOG_FORMAT,
        paths=paths,
    )


def _write_config_atomically(config_file: Path, persisted: PersistedConfig) -> None:
    config_file.parent.mkdir(parents=True, exist_ok=True)
    payload = json.dumps(persisted.model_dump(mode="json"), indent=2) + "\n"
    fd, tmp_name = tempfile.mkstemp(
        dir=config_file.parent,
        prefix=f".{config_file.name}.",
        suffix=".tmp",
    )
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(payload)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp_path, config_file)
    except BaseException:
        try:
            tmp_path.unlink(missing_ok=True)
        except OSError:
            pass
        raise


def _load_env_for_dir(app_dir: Path) -> None:
    if app_dir.resolve() != APP_DIR:
        load_dotenv(app_dir / ".env")


class ConfigStore:
    """Thread-safe store managing validated `PersistedConfig` and immutable `AppConfig` snapshots."""

    def __init__(
        self,
        app_dir: Path = APP_DIR,
        *,
        logger: logging.Logger | None = None,
    ) -> None:
        _load_env_for_dir(app_dir)
        self._soniox_api_key = os.environ.get("SONIOX_API_KEY", "")
        self._paths = _resolve_paths_for_dir(app_dir)
        self._logger = (
            logger
            if logger is not None
            else logging.getLogger(f"{APP_LOGGER_NAME}.config")
        )
        self._lock = threading.RLock()
        self._subscribers: list[Callable[[AppConfig], None]] = []
        self._last_error: str | None = None
        initial, error = self._read_persisted_config()
        if error is not None:
            self._last_error = error
            self._logger.error("%s", error)
            self._persisted = PersistedConfig()
        else:
            self._persisted = initial if initial is not None else PersistedConfig()
        self._current = _build_app_config(
            self._persisted,
            soniox_api_key=self._soniox_api_key,
            paths=self._paths,
        )

    @property
    def current(self) -> AppConfig:
        """Return the current immutable `AppConfig` snapshot."""
        with self._lock:
            return self._current

    @property
    def persisted(self) -> PersistedConfig:
        """Return the current validated non-secret `PersistedConfig`."""
        with self._lock:
            return self._persisted

    @property
    def last_error(self) -> str | None:
        """Return the most recent load/reload error message, or `None` when healthy."""
        with self._lock:
            return self._last_error

    def attach_logger(self, logger: logging.Logger) -> None:
        """Attach a configured runtime logger and emit any deferred startup load error."""
        with self._lock:
            self._logger = logger
            deferred_error = self._last_error
        if deferred_error is not None:
            logger.error("%s", deferred_error)

    def subscribe(
        self,
        listener: Callable[[AppConfig], None],
        *,
        emit_current: bool = False,
    ) -> Callable[[], None]:
        """Register `listener` for config snapshot updates and return an unsubscribe callback."""
        with self._lock:
            if listener not in self._subscribers:
                self._subscribers.append(listener)
            snapshot = self._current

        if emit_current:
            self._notify_subscribers([listener], snapshot)

        def unsubscribe() -> None:
            with self._lock:
                try:
                    self._subscribers.remove(listener)
                except ValueError:
                    pass

        return unsubscribe

    def reload(self) -> bool:
        """Reload `config.json` from disk if present.

        Returns `True` when the file is absent or valid, and `False` when the file
        is malformed or fails validation (retaining the last valid snapshot).
        """
        with self._lock:
            loaded, error = self._read_persisted_config()
            if error is not None:
                self._last_error = error
                self._logger.error("%s", error)
                return False

            self._last_error = None
            target = loaded if loaded is not None else PersistedConfig()
            if target == self._persisted:
                return True

            snapshot, listeners = self._apply_persisted_locked(target)

        self._logger.info(
            "Reloaded configuration from %s (stt=%s, injection=%s, silence_timeout=%gs, "
            "ideal_flush_words=%d, failsafe_multiplier=%g, restore_delay=%gs)",
            self._paths.config_file,
            snapshot.active_stt_provider,
            snapshot.active_injection_method,
            snapshot.silence_timeout_seconds,
            snapshot.ideal_flush_word_count,
            snapshot.failsafe_flush_multiplier,
            snapshot.clipboard_restore_delay_sec,
        )
        self._notify_subscribers(listeners, snapshot)
        return True

    def save(self, config: PersistedConfig | Mapping[str, Any]) -> AppConfig:
        """Validate `config`, persist atomically to `config.json`, and swap snapshot."""
        if isinstance(config, PersistedConfig):
            validated = config
        else:
            _reject_unknown_fields(config.keys())
            validated = PersistedConfig.model_validate(config)
        return self._persist_and_notify(validated)

    def update(self, **changes: object) -> AppConfig:
        """Validate partial `changes`, persist atomically, and swap snapshot."""
        _reject_unknown_fields(changes.keys())
        with self._lock:
            merged = self._persisted.model_dump()
            merged.update(changes)
            validated = PersistedConfig.model_validate(merged)
            return self._persist_and_notify(validated)

    def _persist_and_notify(self, validated: PersistedConfig) -> AppConfig:
        with self._lock:
            _write_config_atomically(self._paths.config_file, validated)
            self._last_error = None
            snapshot, listeners = self._apply_persisted_locked(validated)

        if listeners:
            self._notify_subscribers(listeners, snapshot)
        return snapshot

    def _apply_persisted_locked(
        self,
        validated: PersistedConfig,
    ) -> tuple[AppConfig, list[Callable[[AppConfig], None]]]:
        changed = validated != self._persisted
        self._persisted = validated
        self._current = _build_app_config(
            validated,
            soniox_api_key=self._soniox_api_key,
            paths=self._paths,
        )
        listeners = list(self._subscribers) if changed else []
        return self._current, listeners

    def _read_persisted_config(self) -> tuple[PersistedConfig | None, str | None]:
        config_file = self._paths.config_file
        if not config_file.exists():
            return None, None
        try:
            raw_text = config_file.read_text(encoding="utf-8")
            parsed = json.loads(raw_text)
        except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
            return (
                None,
                f"Failed to load config from {config_file}: {one_line(exc)}; "
                "retaining last valid configuration.",
            )

        try:
            validated = PersistedConfig.model_validate(parsed)
        except ValidationError as exc:
            return (
                None,
                f"Invalid config values in {config_file}: {one_line(exc)}; "
                "retaining last valid configuration.",
            )
        return validated, None

    def _notify_subscribers(
        self,
        listeners: list[Callable[[AppConfig], None]],
        snapshot: AppConfig,
    ) -> None:
        for listener in listeners:
            try:
                listener(snapshot)
            except Exception as exc:
                self._logger.error(
                    "Config subscriber failed: %s", one_line(exc)
                )


def _reject_unknown_fields(keys: Any) -> None:
    unknown = set(keys) - set(PersistedConfig.model_fields.keys())
    if unknown:
        raise ValueError(f"Unknown config fields: {', '.join(sorted(unknown))}")


def load_app_config(app_dir: Path = APP_DIR) -> AppConfig:
    """Load `.env` from `app_dir` once and return immutable application settings."""
    return ConfigStore(app_dir=app_dir).current


load_dotenv(APP_DIR / ".env")
CONFIG: AppConfig = load_app_config()
