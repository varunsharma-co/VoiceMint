"""Public facade for cross-layer shared utilities."""

from .lifecycle import SupportsClose, close_quietly
from .text import one_line

__all__ = [
    "SupportsClose",
    "close_quietly",
    "one_line",
]
