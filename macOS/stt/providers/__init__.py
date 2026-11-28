"""Public facade for speech-to-text providers, transport, and protocol handling."""

from .ports import (
    ByteSocket,
    SonioxServerMessage,
    SonioxToken,
    TranscriptAssembler,
    TranscriptUpdate,
)
from .soniox_protocol import (
    SonioxHandshake,
    SonioxSettings,
    TokenAssembler,
    build_soniox_handshake,
    parse_soniox_message,
)
from .soniox_socket import SonioxSocket

__all__ = [
    "ByteSocket",
    "SonioxHandshake",
    "SonioxServerMessage",
    "SonioxSettings",
    "SonioxSocket",
    "SonioxToken",
    "TokenAssembler",
    "TranscriptAssembler",
    "TranscriptUpdate",
    "build_soniox_handshake",
    "parse_soniox_message",
]
