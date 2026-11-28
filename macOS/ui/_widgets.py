"""Shared AppKit widget construction helpers for VoiceMint macOS windows."""

import AppKit
import Foundation


def make_rounded_button(
    title: str,
    x: float,
    y: float,
    width: float,
    height: float,
    target: object,
    action: str | None,
    *,
    key_equivalent: str = "",
) -> AppKit.NSButton:
    """Create a standard rounded `NSButton` positioned at `(x, y)`."""
    button = AppKit.NSButton.buttonWithTitle_target_action_(title, target, action)
    button.setBezelStyle_(AppKit.NSBezelStyleRounded)
    button.setFrame_(Foundation.NSMakeRect(x, y, width, height))
    if key_equivalent:
        button.setKeyEquivalent_(key_equivalent)
    return button
