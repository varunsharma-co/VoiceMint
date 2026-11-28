"""Soniox configuration, handshake builder, payload parser, and token assembler."""

import json
from dataclasses import dataclass
from typing import TypedDict

from .ports import SonioxServerMessage, SonioxToken, TranscriptUpdate

_END_TOKEN = "<end>"


@dataclass(frozen=True)
class SonioxSettings:
    """Immutable connection and recognition parameters for Soniox."""

    websocket_url: str
    model: str
    language_hints: tuple[str, ...]
    language_hints_strict: bool
    enable_language_identification: bool
    enable_speaker_diarization: bool
    enable_endpoint_detection: bool
    max_endpoint_delay_ms: int
    audio_format: str
    sample_rate: int
    channels: int
    ping_interval_seconds: int
    ping_timeout_seconds: int


class SonioxHandshake(TypedDict):
    """JSON object schema for the initial Soniox WebSocket frame."""

    api_key: str
    model: str
    language_hints: list[str]
    language_hints_strict: bool
    enable_language_identification: bool
    enable_speaker_diarization: bool
    enable_endpoint_detection: bool
    max_endpoint_delay_ms: int
    audio_format: str
    sample_rate: int
    num_channels: int


def build_soniox_handshake(api_key: str, settings: SonioxSettings) -> SonioxHandshake:
    """Build the initial Soniox configuration frame. No other fields belong here."""
    return {
        "api_key": api_key,
        "model": settings.model,
        "language_hints": list(settings.language_hints),
        "language_hints_strict": settings.language_hints_strict,
        "enable_language_identification": settings.enable_language_identification,
        "enable_speaker_diarization": settings.enable_speaker_diarization,
        "enable_endpoint_detection": settings.enable_endpoint_detection,
        "max_endpoint_delay_ms": settings.max_endpoint_delay_ms,
        "audio_format": settings.audio_format,
        "sample_rate": settings.sample_rate,
        "num_channels": settings.channels,
    }


def parse_soniox_message(raw: str) -> SonioxServerMessage | None:
    """Decode and validate a raw JSON frame from Soniox."""
    payload = json.loads(raw)
    if not isinstance(payload, dict):
        return None

    raw_error_code = payload.get("error_code")
    error_code: int | str | None = (
        raw_error_code if isinstance(raw_error_code, (int, str)) and raw_error_code else None
    )
    raw_error_message = payload.get("error_message", "")
    error_message = raw_error_message if isinstance(raw_error_message, str) else str(raw_error_message)

    parsed_tokens: list[SonioxToken] = []
    raw_tokens = payload.get("tokens")
    if isinstance(raw_tokens, list):
        for item in raw_tokens:
            if not isinstance(item, dict):
                continue
            text = item.get("text")
            if not isinstance(text, str) or text == "" or text == _END_TOKEN:
                continue
            parsed_tokens.append(
                SonioxToken(text=text, is_final=bool(item.get("is_final")))
            )

    return SonioxServerMessage(
        error_code=error_code,
        error_message=error_message,
        tokens=tuple(parsed_tokens),
        finished=bool(payload.get("finished")),
    )


class TokenAssembler:
    """Token rules: accumulate finals, replace interim, drop `<end>`."""

    def __init__(self) -> None:
        self._committed: list[str] = []

    def apply(self, message: SonioxServerMessage) -> TranscriptUpdate | None:
        """Apply validated tokens from `message` and return the updated utterance."""
        interim: list[str] = []
        new_finals = 0

        for token in message.tokens:
            if token.is_final:
                self._committed.append(token.text)
                new_finals += 1
            else:
                interim.append(token.text)

        rendered = "".join(self._committed) + "".join(interim)
        is_final = new_finals > 0 and not interim
        should_notify = rendered != "" or is_final
        if is_final:
            self._committed = []
        if not should_notify:
            return None
        return TranscriptUpdate(text=rendered, is_final=is_final)
