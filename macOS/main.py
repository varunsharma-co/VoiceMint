"""Run a live transcript from the default microphone."""

import sys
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
from ui import TranscriptPrinter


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


def _build_soniox_settings(cfg: AppConfig) -> SonioxSettings:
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


def _build_socket(cfg: AppConfig, soniox_settings: SonioxSettings) -> ByteSocket:
    if cfg.stt_provider == "soniox":
        return SonioxSocket(soniox_settings)
    raise ValueError(f"Unsupported STT provider: {cfg.stt_provider}")


def build_session(cfg: AppConfig, writer: TextIO) -> DictationSession:
    """Wire application settings and concrete ports into a `DictationSession`."""
    soniox_settings = _build_soniox_settings(cfg)
    return DictationSession(
        api_key=cfg.soniox_api_key,
        audio=_build_audio_source(cfg),
        socket=_build_socket(cfg, soniox_settings),
        view=TranscriptPrinter(writer),
        session_settings=SessionSettings(
            receive_timeout_seconds=cfg.receive_timeout_seconds,
            send_poll_timeout_seconds=cfg.send_poll_timeout_seconds,
            sender_join_timeout_seconds=cfg.sender_join_timeout_seconds,
        ),
        soniox_settings=soniox_settings,
        assembler=TokenAssembler(),
    )


def main() -> int:
    """Entry point for the macOS live dictation CLI."""
    session = build_session(CONFIG, sys.stdout)
    return session.run()


if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        sys.exit(0)
