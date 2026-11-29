"""Public facade for cross-layer shared utilities."""

from .files import write_text_atomically
from .lifecycle import SupportsClose, close_quietly
from .logging_setup import configure_logging
from .paths import AppPaths, resolve_app_paths
from .text import one_line

__all__ = [
    "AppPaths",
    "SupportsClose",
    "close_quietly",
    "configure_logging",
    "one_line",
    "resolve_app_paths",
    "write_text_atomically",
]
