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
from .silence import SilenceDetector

__all__ = [
    "AudioSettings",
    "AudioSource",
    "ByteSocket",
    "DefaultMicrophone",
    "DictationSession",
    "MicrophoneOpenError",
    "SessionSettings",
    "SilenceDetector",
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
