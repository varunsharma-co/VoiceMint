"""Feedback port defining audible chime and desktop notification primitives."""

from typing import Protocol


class FeedbackPort(Protocol):
    """Port for audible chimes and desktop notifications during dictation lifecycle."""

    def play_start_chime(self) -> None:
        """Play the dictation-listening start chime without raising or blocking."""

    def play_stop_chime(self) -> None:
        """Play the dictation-stopped chime without raising or blocking."""

    def send_notification(self, title: str, message: str) -> None:
        """Display a non-blocking desktop notification without raising."""
