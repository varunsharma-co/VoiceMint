"""Launch the macOS VoiceMint AppKit window and live terminal dictation."""

import logging
import sys
from collections.abc import Callable
from typing import TextIO

from config import CONFIG, AppConfig
from stt import (
    AudioSettings,
    AudioSource,
    ByteSocket,
    DefaultMicrophone,
    DictationSession,
    SessionSettings,
    SonioxSettings,
    SonioxSocket,
    TokenAssembler,
)
from text_injection import (
    ClipboardInjector,
    ClipboardPort,
    ClipboardSettings,
    MacOSClipboardPort,
)
from ui import (
    AppController,
    FeedbackPort,
    MacOSFeedbackPort,
    MainWindow,
    SessionState,
    TranscriptPrinter,
    dispatch_to_appkit_main,
)
from utils import configure_logging


def _build_audio_source(cfg: AppConfig) -> AudioSource:
    if cfg.audio_provider == "sounddevice":
        return DefaultMicrophone(
            AudioSettings(
                sample_rate=cfg.sample_rate,
                channels=cfg.channels,
                frames_per_block=cfg.frames_per_block,
            )
        )
    raise ValueError(f"Unsupported audio provider: {cfg.audio_provider}")


def build_soniox_settings(cfg: AppConfig) -> SonioxSettings:
    """Construct immutable Soniox settings from `cfg`."""
    return SonioxSettings(
        websocket_url=cfg.soniox_websocket_url,
        model=cfg.soniox_model,
        language_hints=cfg.language_hints,
        language_hints_strict=cfg.language_hints_strict,
        enable_language_identification=cfg.enable_language_identification,
        enable_speaker_diarization=cfg.enable_speaker_diarization,
        enable_endpoint_detection=cfg.enable_endpoint_detection,
        max_endpoint_delay_ms=cfg.max_endpoint_delay_ms,
        audio_format=cfg.audio_format,
        sample_rate=cfg.sample_rate,
        channels=cfg.channels,
        ping_interval_seconds=cfg.ping_interval_seconds,
        ping_timeout_seconds=cfg.ping_timeout_seconds,
    )


def build_session_settings(cfg: AppConfig) -> SessionSettings:
    """Construct immutable session timeout settings from `cfg`."""
    return SessionSettings(
        receive_timeout_seconds=cfg.receive_timeout_seconds,
        send_poll_timeout_seconds=cfg.send_poll_timeout_seconds,
        sender_join_timeout_seconds=cfg.sender_join_timeout_seconds,
    )


def build_clipboard_settings(cfg: AppConfig) -> ClipboardSettings:
    """Construct immutable clipboard injection settings from `cfg`."""
    return ClipboardSettings(
        ideal_flush_word_count=cfg.ideal_flush_word_count,
        failsafe_flush_multiplier=cfg.failsafe_flush_multiplier,
        clipboard_restore_delay_sec=cfg.clipboard_restore_delay_sec,
    )


def _build_socket(cfg: AppConfig, soniox_settings: SonioxSettings) -> ByteSocket:
    if cfg.stt_provider == "soniox":
        return SonioxSocket(soniox_settings)
    raise ValueError(f"Unsupported STT provider: {cfg.stt_provider}")


def build_session(cfg: AppConfig, writer: TextIO) -> DictationSession:
    """Wire application settings and concrete ports into a `DictationSession`."""
    soniox_settings = build_soniox_settings(cfg)
    return DictationSession(
        api_key=cfg.soniox_api_key,
        audio=_build_audio_source(cfg),
        socket=_build_socket(cfg, soniox_settings),
        view=TranscriptPrinter(writer),
        session_settings=build_session_settings(cfg),
        soniox_settings=soniox_settings,
        assembler=TokenAssembler(),
    )


def build_controller(
    cfg: AppConfig,
    writer: TextIO,
    on_state_change: Callable[[SessionState], None],
    dispatch_to_main: Callable[[Callable[[], None]], None] | None = None,
    on_error: Callable[[str], None] | None = None,
    logger: logging.Logger | None = None,
    clipboard_port: ClipboardPort | None = None,
    on_warning: Callable[[str], None] | None = None,
    feedback_port: FeedbackPort | None = None,
) -> AppController:
    """Wire application settings, live terminal view, and factories into `AppController`."""
    soniox_settings = build_soniox_settings(cfg)
    port = clipboard_port if clipboard_port is not None else MacOSClipboardPort()
    injector = ClipboardInjector(
        port=port,
        settings=build_clipboard_settings(cfg),
        logger=logger.getChild("text_injection") if logger is not None else None,
    )
    feedback = (
        feedback_port
        if feedback_port is not None
        else MacOSFeedbackPort(
            start_chime_path=cfg.paths.start_chime_file,
            stop_chime_path=cfg.paths.stop_chime_file,
            notification_timeout_seconds=cfg.notification_timeout_seconds,
            logger=logger.getChild("ui.feedback") if logger is not None else None,
        )
    )
    return AppController(
        api_key=cfg.soniox_api_key,
        audio_factory=lambda: _build_audio_source(cfg),
        socket_factory=lambda: _build_socket(cfg, soniox_settings),
        view=TranscriptPrinter(writer),
        session_settings=build_session_settings(cfg),
        soniox_settings=soniox_settings,
        on_state_change=on_state_change,
        shutdown_join_timeout_seconds=cfg.shutdown_join_timeout_seconds,
        dispatch_to_main=dispatch_to_main,
        on_error=on_error,
        logger=logger,
        injector=injector,
        silence_timeout_seconds=cfg.silence_timeout_seconds,
        accessibility_port=port,
        on_warning=on_warning,
        feedback_port=feedback,
    )


def main() -> int:
    """Entry point for the macOS VoiceMint AppKit application."""
    logger = configure_logging(
        CONFIG.paths.log_file,
        log_keep_days=CONFIG.log_keep_days,
        logger_name=CONFIG.app_logger_name,
        log_format=CONFIG.log_format,
    )
    logger.info("Starting VoiceMint macOS application")
    window = MainWindow(
        width=CONFIG.window_width,
        height=CONFIG.window_height,
        signal_poll_interval_seconds=CONFIG.signal_poll_interval_seconds,
        logger=logger.getChild("ui.main_window"),
    )
    controller = build_controller(
        CONFIG,
        sys.stdout,
        on_state_change=window.render_state,
        dispatch_to_main=dispatch_to_appkit_main,
        on_error=window.show_error,
        logger=logger.getChild("ui.controller"),
        on_warning=window.show_warning,
    )
    window.bind_handlers(
        on_start=controller.start,
        on_stop=controller.stop,
        on_close=controller.shutdown,
        on_ready=controller.check_accessibility,
    )
    try:
        return window.run()
    finally:
        logger.info("VoiceMint macOS application exited")


if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        sys.exit(0)
