"""Launch the macOS VoiceMint AppKit window and live terminal dictation."""

import logging
import sys
from collections.abc import Callable
from typing import TextIO

from config import APP_DIR, AppConfig, ConfigStore
from history import HistorySettings, HistoryStore, HistoryStorePort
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


def build_history_settings(cfg: AppConfig) -> HistorySettings:
    """Construct immutable session history settings from `cfg`."""
    return HistorySettings(
        max_history_messages=cfg.max_history_messages,
        history_save_interval_minutes=cfg.history_save_interval_minutes,
    )


def _build_socket(cfg: AppConfig, soniox_settings: SonioxSettings) -> ByteSocket:
    if cfg.active_stt_provider == "soniox":
        return SonioxSocket(soniox_settings)
    raise ValueError(f"Unsupported STT provider: {cfg.active_stt_provider}")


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
    cfg: AppConfig | ConfigStore,
    writer: TextIO,
    on_state_change: Callable[[SessionState], None],
    dispatch_to_main: Callable[[Callable[[], None]], None] | None = None,
    on_error: Callable[[str], None] | None = None,
    logger: logging.Logger | None = None,
    clipboard_port: ClipboardPort | None = None,
    on_warning: Callable[[str], None] | None = None,
    feedback_port: FeedbackPort | None = None,
    audio_factory: Callable[[], AudioSource] | None = None,
    socket_factory: Callable[[], ByteSocket] | None = None,
    history_store: HistoryStorePort | None = None,
) -> AppController:
    """Wire application settings, live terminal view, and factories into `AppController`."""
    store = cfg if isinstance(cfg, ConfigStore) else None
    snapshot = cfg.current if isinstance(cfg, ConfigStore) else cfg
    if snapshot.active_injection_method != "clipboard":
        raise ValueError(
            f"Unsupported injection method: {snapshot.active_injection_method}"
        )

    soniox_settings = build_soniox_settings(snapshot)
    port = clipboard_port if clipboard_port is not None else MacOSClipboardPort()
    injector = ClipboardInjector(
        port=port,
        settings=build_clipboard_settings(snapshot),
        logger=logger.getChild("text_injection") if logger is not None else None,
    )
    resolved_history_store: HistoryStorePort = (
        history_store
        if history_store is not None
        else HistoryStore(
            history_file=snapshot.paths.history_file,
            settings=build_history_settings(snapshot),
            logger=logger.getChild("history") if logger is not None else None,
        )
    )
    unsubscribe_config: Callable[[], None] | None = None
    if store is not None:
        def _on_config_update(updated: AppConfig) -> None:
            injector.update_settings(build_clipboard_settings(updated))
            resolved_history_store.update_settings(build_history_settings(updated))

        unsubscribe_config = store.subscribe(_on_config_update)

    feedback = (
        feedback_port
        if feedback_port is not None
        else MacOSFeedbackPort(
            start_chime_path=snapshot.paths.start_chime_file,
            stop_chime_path=snapshot.paths.stop_chime_file,
            notification_timeout_seconds=snapshot.notification_timeout_seconds,
            logger=logger.getChild("ui.feedback") if logger is not None else None,
        )
    )
    resolved_audio_factory = (
        audio_factory
        if audio_factory is not None
        else lambda: _build_audio_source(store.current if store is not None else snapshot)
    )
    resolved_socket_factory = (
        socket_factory
        if socket_factory is not None
        else lambda: _build_socket(
            store.current if store is not None else snapshot,
            soniox_settings,
        )
    )
    return AppController(
        api_key=snapshot.soniox_api_key,
        audio_factory=resolved_audio_factory,
        socket_factory=resolved_socket_factory,
        view=TranscriptPrinter(writer),
        session_settings=build_session_settings(snapshot),
        soniox_settings=soniox_settings,
        on_state_change=on_state_change,
        shutdown_join_timeout_seconds=snapshot.shutdown_join_timeout_seconds,
        dispatch_to_main=dispatch_to_main,
        on_error=on_error,
        logger=logger,
        injector=injector,
        silence_timeout_seconds=(
            None if store is not None else snapshot.silence_timeout_seconds
        ),
        accessibility_port=port,
        on_warning=on_warning,
        feedback_port=feedback,
        config_store=store,
        on_shutdown=unsubscribe_config,
        history_store=resolved_history_store,
        clipboard_port=port,
    )


def main() -> int:
    """Entry point for the macOS VoiceMint AppKit application."""
    store = ConfigStore(APP_DIR)
    initial_cfg = store.current
    logger = configure_logging(
        initial_cfg.paths.log_file,
        log_keep_days=initial_cfg.log_keep_days,
        logger_name=initial_cfg.app_logger_name,
        log_format=initial_cfg.log_format,
    )
    store.attach_logger(logger.getChild("config"))
    logger.info("Starting VoiceMint macOS application")
    window = MainWindow(
        width=initial_cfg.window_width,
        height=initial_cfg.window_height,
        signal_poll_interval_seconds=initial_cfg.signal_poll_interval_seconds,
        logger=logger.getChild("ui.main_window"),
    )
    controller = build_controller(
        store,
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
        on_open_settings=controller.open_settings,
        on_save_settings=controller.save_settings,
        on_cancel_settings=controller.cancel_settings,
        on_open_history=controller.get_recent_history,
        on_copy_history=controller.copy_history_entry,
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
