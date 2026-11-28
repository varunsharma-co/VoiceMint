"""Central configuration, defaults, active providers, and `.env` secret loading."""

import os
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv

from utils import AppPaths, resolve_app_paths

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
STT_PROVIDER: str = "soniox"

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
NOTIFICATION_TIMEOUT_SECONDS: float = 5.0


@dataclass(frozen=True)
class AppConfig:
    """Immutable snapshot of application settings and loaded secrets."""

    audio_provider: str
    stt_provider: str
    soniox_api_key: str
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


def load_app_config(app_dir: Path = APP_DIR) -> AppConfig:
    """Load `.env` from `app_dir` once and return immutable application settings."""
    load_dotenv(app_dir / ".env")
    paths = resolve_app_paths(
        app_dir,
        log_dir_name=LOG_DIR_NAME,
        log_file_name=LOG_FILE_NAME,
        config_file_name=CONFIG_FILE_NAME,
        history_file_name=HISTORY_FILE_NAME,
        assets_dir_name=ASSETS_DIR_NAME,
        start_chime_file_name=START_CHIME_FILE_NAME,
        stop_chime_file_name=STOP_CHIME_FILE_NAME,
    )
    return AppConfig(
        audio_provider=AUDIO_PROVIDER,
        stt_provider=STT_PROVIDER,
        soniox_api_key=os.environ.get("SONIOX_API_KEY", ""),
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
        silence_timeout_seconds=SILENCE_TIMEOUT_SECONDS,
        window_width=WINDOW_WIDTH,
        window_height=WINDOW_HEIGHT,
        ideal_flush_word_count=IDEAL_FLUSH_WORD_COUNT,
        failsafe_flush_multiplier=FAILSAFE_FLUSH_MULTIPLIER,
        clipboard_restore_delay_sec=CLIPBOARD_RESTORE_DELAY_SEC,
        notification_timeout_seconds=NOTIFICATION_TIMEOUT_SECONDS,
        log_keep_days=LOG_KEEP_DAYS,
        app_logger_name=APP_LOGGER_NAME,
        log_format=LOG_FORMAT,
        paths=paths,
    )


CONFIG: AppConfig = load_app_config()
