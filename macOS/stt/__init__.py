"""Public facade for the speech-to-text domain."""

from .dictation import DictationSession
from .microphone import DefaultMicrophone
from .ports import (
    AudioSettings,
    AudioSource,
    MicrophoneOpenError,
    SessionSettings,
    TranscriptView,
)
from .providers import (
    ByteSocket,
    SonioxHandshake,
    SonioxServerMessage,
    SonioxSettings,
    SonioxSocket,
    SonioxToken,
    TokenAssembler,
    TranscriptAssembler,
    TranscriptUpdate,
    build_soniox_handshake,
    parse_soniox_message,
)

__all__ = [
    "AudioSettings",
    "AudioSource",
    "ByteSocket",
    "DefaultMicrophone",
    "DictationSession",
    "MicrophoneOpenError",
    "SessionSettings",
    "SonioxHandshake",
    "SonioxServerMessage",
    "SonioxSettings",
    "SonioxSocket",
    "SonioxToken",
    "TokenAssembler",
    "TranscriptAssembler",
    "TranscriptUpdate",
    "TranscriptView",
    "build_soniox_handshake",
    "parse_soniox_message",
]
