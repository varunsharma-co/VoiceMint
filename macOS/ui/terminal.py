"""Terminal transcript renderer. Partials redraw one line; each final starts the next."""

import sys
from typing import TextIO

_CLEAR_TO_END = "\x1b[K"
_PARTIAL = "[PARTIAL] "
_FINAL = "[FINAL] "


class TranscriptPrinter:
    """Render live dictation output, warnings, and errors to terminal streams."""

    def __init__(self, writer: TextIO, error_writer: TextIO | None = None) -> None:
        self._writer = writer
        self._error_writer = error_writer
        self._line_open = False
        self._partial = ""

    def listening(self, device_name: str) -> None:
        """Print the listening banner for `device_name`."""
        self._write(f"Listening on {device_name}. Ctrl+C stops the session.\n")

    def partial_line(self, text: str) -> None:
        """Overwrite the current terminal line with an interim transcript."""
        if text == "":
            return
        self._partial = text
        self._write(f"\r{_PARTIAL}{text}{_CLEAR_TO_END}")
        self._line_open = True

    def final_utterance(self, text: str) -> None:
        """Commit a finalized utterance below any open partial line."""
        if text == "":
            return
        # Leave the latest partial in the scrollback, then print the final
        # underneath it and leave a blank line for the next utterance.
        if self._line_open:
            self._write("\n")
        self._partial = ""
        self._line_open = False
        self._write(f"{_FINAL}{text}\n\n")

    def end_partial_line(self) -> None:
        """Terminate an open partial line with a newline."""
        if not self._line_open:
            return
        self._write("\n")
        self._line_open = False
        self._partial = ""

    def redraw(self) -> None:
        """Rewrite the open partial so a stderr warning does not leave it torn."""
        if not self._line_open or self._partial == "":
            return
        self._write(f"\r{_PARTIAL}{self._partial}{_CLEAR_TO_END}")

    def warning(self, text: str) -> None:
        """Write a status warning to stderr and redraw any open partial line."""
        err = self._error_writer if self._error_writer is not None else sys.stderr
        # Clear to the end of the line. A short warning must not leave the
        # tail of a longer partial in the scrollback when stderr shares the cursor.
        err.write(f"\r{text}{_CLEAR_TO_END}\n")
        err.flush()
        self.redraw()

    def notice(self, text: str) -> None:
        """Close any open partial line and write a lifecycle notice."""
        self._write_line(text)

    def error(self, text: str) -> None:
        """Close any open partial line and write a fatal error message."""
        self._write_line(text)

    def _write_line(self, text: str) -> None:
        self.end_partial_line()
        self._write(f"{text}\n")

    def _write(self, text: str) -> None:
        self._writer.write(text)
        self._writer.flush()
