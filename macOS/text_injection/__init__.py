"""Public facade for clipboard-based text injection and OS pasteboard ports."""

from .clipboard_injector import ClipboardInjector
from .macos_clipboard import MacOSClipboardPort
from .ports import (
    AccessibilityPort,
    ClipboardPort,
    ClipboardSettings,
    PasteboardEntry,
    PasteboardItemSnapshot,
    PasteboardSnapshot,
    TextInjector,
)

__all__ = [
    "AccessibilityPort",
    "ClipboardInjector",
    "ClipboardPort",
    "ClipboardSettings",
    "MacOSClipboardPort",
    "PasteboardEntry",
    "PasteboardItemSnapshot",
    "PasteboardSnapshot",
    "TextInjector",
]
