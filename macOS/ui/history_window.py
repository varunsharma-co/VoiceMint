"""Native macOS AppKit scrollable History Viewer window with per-card Copy action."""

import logging
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import datetime

import AppKit
import Foundation
import objc

from config import (
    HISTORY_COPY_RESET_DELAY_SECONDS,
    HISTORY_VIEWER_LIMIT,
    HISTORY_VIEWER_WINDOW_HEIGHT,
    HISTORY_VIEWER_WINDOW_WIDTH,
)
from history import HistoryEntry

from ._widgets import make_rounded_button

_SCROLL_INSET = 14.0
_CARD_PADDING = 12.0
_CARD_SPACING = 10.0
_COPY_BUTTON_WIDTH = 84.0
_COPY_BUTTON_HEIGHT = 26.0
_EMPTY_STATE_MESSAGE = (
    "No dictation history yet.\nCompleted dictation sessions will appear here."
)


@dataclass
class _HistoryCard:
    """View references and payload for a single rendered history entry card."""

    text: str
    container: AppKit.NSBox
    text_field: AppKit.NSTextField
    copy_button: AppKit.NSButton


class _FlippedView(AppKit.NSView):  # type: ignore[misc]
    """Top-down coordinate NSView for vertical card stacking inside an NSScrollView."""

    def isFlipped(self) -> bool:
        return True


class _HistoryWindowDelegate(Foundation.NSObject):  # type: ignore[misc]
    """Objective-C delegate bridging Copy button clicks, reset timers, and window close."""

    def initWithOwner_(self, owner: "HistoryViewerWindow") -> "_HistoryWindowDelegate | None":
        self = objc.super(_HistoryWindowDelegate, self).init()
        if self is None:
            return None
        self._owner = owner
        return self

    def onCopyCard_(self, sender: AppKit.NSButton) -> None:
        self._owner._handle_copy_card(int(sender.tag()))

    def onResetCopyTimer_(self, timer: Foundation.NSTimer) -> None:
        user_info = timer.userInfo()
        if user_info is not None:
            self._owner._handle_reset_copy(int(user_info))

    def windowWillClose_(self, _notification: object) -> None:
        self._owner._handle_window_will_close()


def _format_timestamp(raw: str) -> str:
    cleaned = raw.strip()
    if not cleaned:
        return "Recent session"
    try:
        parsed = datetime.fromisoformat(cleaned)
        return parsed.strftime("%b %d, %Y · %I:%M:%S %p")
    except ValueError:
        return cleaned


class HistoryViewerWindow:
    """Dedicated scrollable native AppKit window showing up to 3 newest dictation sessions."""

    def __init__(
        self,
        *,
        on_copy: Callable[[str], bool] | None = None,
        copy_reset_delay_seconds: float = HISTORY_COPY_RESET_DELAY_SECONDS,
        max_display_entries: int = HISTORY_VIEWER_LIMIT,
        width: float = HISTORY_VIEWER_WINDOW_WIDTH,
        height: float = HISTORY_VIEWER_WINDOW_HEIGHT,
        logger: logging.Logger | None = None,
    ) -> None:
        self._on_copy = on_copy
        self._copy_reset_delay_seconds = copy_reset_delay_seconds
        self._max_display_entries = max_display_entries
        self._width = width
        self._height = height
        self._logger = logger

        self._delegate: _HistoryWindowDelegate | None = None
        self._window: AppKit.NSWindow | None = None
        self._scroll_view: AppKit.NSScrollView | None = None
        self._document_view: _FlippedView | None = None
        self._empty_label: AppKit.NSTextField | None = None
        self._cards: list[_HistoryCard] = []
        self._reset_timers: dict[int, Foundation.NSTimer] = {}
        self._is_open = False
        self._suppress_close_callback = False

    @property
    def is_open(self) -> bool:
        """Return whether the History Viewer window is currently visible."""
        if self._window is None:
            return False
        return self._is_open and bool(self._window.isVisible())

    def open_with(
        self,
        entries: Sequence[HistoryEntry],
        *,
        app: AppKit.NSApplication | None = None,
        floating: bool = False,
    ) -> None:
        """Populate cards from `entries` (up to 3 newest first) and show/focus the window."""
        if self._window is None:
            self._build_window()
        assert self._window is not None

        self._populate(list(entries)[: self._max_display_entries])

        level = (
            AppKit.NSFloatingWindowLevel if floating else AppKit.NSNormalWindowLevel
        )
        self._window.setLevel_(level)
        if not self._is_open:
            self._window.center()
        self._is_open = True
        self.focus(app=app)

    def focus(self, *, app: AppKit.NSApplication | None = None) -> None:
        """Bring the existing History Viewer window to the front."""
        if self._window is None:
            return
        self._window.makeKeyAndOrderFront_(None)
        if app is not None:
            app.activateIgnoringOtherApps_(True)

    def close(self) -> None:
        """Hide the History Viewer window and cancel any active button reset timers."""
        self._cancel_reset_timers()
        self._is_open = False
        if self._window is not None:
            self._suppress_close_callback = True
            try:
                self._window.orderOut_(None)
            finally:
                self._suppress_close_callback = False

    def _build_window(self) -> None:
        delegate = _HistoryWindowDelegate.alloc().initWithOwner_(self)
        assert delegate is not None
        self._delegate = delegate

        style = AppKit.NSWindowStyleMaskTitled | AppKit.NSWindowStyleMaskClosable
        rect = Foundation.NSMakeRect(0.0, 0.0, self._width, self._height)
        window = AppKit.NSWindow.alloc().initWithContentRect_styleMask_backing_defer_(
            rect,
            style,
            AppKit.NSBackingStoreBuffered,
            False,
        )
        window.setTitle_("Recent Dictation History")
        window.setReleasedWhenClosed_(False)
        window.setHidesOnDeactivate_(False)
        window.setDelegate_(delegate)

        content = window.contentView()
        assert content is not None

        scroll_rect = Foundation.NSMakeRect(
            _SCROLL_INSET,
            _SCROLL_INSET,
            self._width - (2 * _SCROLL_INSET),
            self._height - (2 * _SCROLL_INSET),
        )
        scroll_view = AppKit.NSScrollView.alloc().initWithFrame_(scroll_rect)
        scroll_view.setHasVerticalScroller_(True)
        scroll_view.setHasHorizontalScroller_(False)
        scroll_view.setAutohidesScrollers_(True)
        scroll_view.setDrawsBackground_(False)
        scroll_view.setBorderType_(AppKit.NSNoBorder)

        doc_width = scroll_rect.size.width
        doc_height = scroll_rect.size.height
        document_view = _FlippedView.alloc().initWithFrame_(
            Foundation.NSMakeRect(0.0, 0.0, doc_width, doc_height)
        )
        scroll_view.setDocumentView_(document_view)
        content.addSubview_(scroll_view)

        empty_label = AppKit.NSTextField.wrappingLabelWithString_(_EMPTY_STATE_MESSAGE)
        empty_label.setAlignment_(AppKit.NSTextAlignmentCenter)
        empty_label.setFont_(AppKit.NSFont.systemFontOfSize_(13.0))
        empty_label.setTextColor_(AppKit.NSColor.secondaryLabelColor())
        empty_label.setHidden_(True)
        document_view.addSubview_(empty_label)

        self._scroll_view = scroll_view
        self._document_view = document_view
        self._empty_label = empty_label
        self._window = window

    def _populate(self, entries: list[HistoryEntry]) -> None:
        self._cancel_reset_timers()
        for card in self._cards:
            card.container.removeFromSuperview()
        self._cards.clear()

        assert self._scroll_view is not None
        assert self._document_view is not None
        assert self._empty_label is not None
        assert self._delegate is not None

        viewport_size = self._scroll_view.contentSize()
        viewport_width = float(viewport_size.width)
        viewport_height = float(viewport_size.height)

        if not entries:
            self._document_view.setFrame_(
                Foundation.NSMakeRect(0.0, 0.0, viewport_width, viewport_height)
            )
            self._empty_label.setFrame_(
                Foundation.NSMakeRect(
                    24.0,
                    max(20.0, (viewport_height - 56.0) / 2.0),
                    max(120.0, viewport_width - 48.0),
                    56.0,
                )
            )
            self._empty_label.setHidden_(False)
            return

        self._empty_label.setHidden_(True)
        card_width = max(240.0, viewport_width - 4.0)
        inner_width = card_width - (2 * _CARD_PADDING)
        cursor_y = 2.0

        for idx, entry in enumerate(entries):
            card = self._build_card(idx, entry, card_width, inner_width)
            frame = card.container.frame()
            card.container.setFrame_(
                Foundation.NSMakeRect(2.0, cursor_y, card_width, frame.size.height)
            )
            self._document_view.addSubview_(card.container)
            self._cards.append(card)
            cursor_y += float(frame.size.height) + _CARD_SPACING

        total_height = max(viewport_height, cursor_y)
        self._document_view.setFrame_(
            Foundation.NSMakeRect(0.0, 0.0, viewport_width, total_height)
        )
        self._document_view.scrollPoint_(Foundation.NSMakePoint(0.0, 0.0))

    def _build_card(
        self,
        index: int,
        entry: HistoryEntry,
        card_width: float,
        inner_width: float,
    ) -> _HistoryCard:
        assert self._delegate is not None

        text_field = AppKit.NSTextField.wrappingLabelWithString_(entry.text)
        text_field.setFont_(AppKit.NSFont.systemFontOfSize_(13.0))
        text_field.setEditable_(False)
        text_field.setSelectable_(True)
        text_field.setDrawsBackground_(False)
        text_field.setBezeled_(False)

        cell = text_field.cell()
        measured_size = cell.cellSizeForBounds_(
            Foundation.NSMakeRect(0.0, 0.0, inner_width, 10_000.0)
        )
        text_height = max(20.0, float(measured_size.height) + 4.0)
        header_height = _COPY_BUTTON_HEIGHT
        card_height = _CARD_PADDING + text_height + 8.0 + header_height + _CARD_PADDING

        box = AppKit.NSBox.alloc().initWithFrame_(
            Foundation.NSMakeRect(0.0, 0.0, card_width, card_height)
        )
        box.setBoxType_(AppKit.NSBoxCustom)
        box.setBorderType_(AppKit.NSLineBorder)
        box.setCornerRadius_(8.0)
        box.setBorderWidth_(1.0)
        box.setBorderColor_(AppKit.NSColor.separatorColor())
        box.setFillColor_(AppKit.NSColor.controlBackgroundColor())
        box.setContentViewMargins_(Foundation.NSMakeSize(0.0, 0.0))

        card_content = box.contentView()
        assert card_content is not None

        header_y = card_height - _CARD_PADDING - header_height
        header_label = AppKit.NSTextField.labelWithString_(
            f"#{index + 1} · {_format_timestamp(entry.timestamp)}"
        )
        header_label.setFrame_(
            Foundation.NSMakeRect(
                _CARD_PADDING,
                header_y + 4.0,
                max(80.0, inner_width - _COPY_BUTTON_WIDTH - 8.0),
                18.0,
            )
        )
        header_label.setFont_(AppKit.NSFont.systemFontOfSize_(11.0))
        header_label.setTextColor_(AppKit.NSColor.secondaryLabelColor())
        card_content.addSubview_(header_label)

        copy_button = make_rounded_button(
            "Copy",
            card_width - _CARD_PADDING - _COPY_BUTTON_WIDTH,
            header_y,
            _COPY_BUTTON_WIDTH,
            _COPY_BUTTON_HEIGHT,
            self._delegate,
            "onCopyCard:",
        )
        copy_button.setTag_(index)
        card_content.addSubview_(copy_button)

        text_field.setFrame_(
            Foundation.NSMakeRect(_CARD_PADDING, _CARD_PADDING, inner_width, text_height)
        )
        card_content.addSubview_(text_field)

        return _HistoryCard(
            text=entry.text,
            container=box,
            text_field=text_field,
            copy_button=copy_button,
        )

    def _handle_copy_card(self, index: int) -> None:
        if index < 0 or index >= len(self._cards):
            return
        if self._on_copy is None:
            return
        card = self._cards[index]
        if not self._on_copy(card.text):
            return
        self._cancel_reset_timer_for(index)
        card.copy_button.setTitle_("Copied!")
        assert self._delegate is not None
        timer = Foundation.NSTimer.timerWithTimeInterval_target_selector_userInfo_repeats_(
            self._copy_reset_delay_seconds,
            self._delegate,
            "onResetCopyTimer:",
            index,
            False,
        )
        Foundation.NSRunLoop.currentRunLoop().addTimer_forMode_(
            timer, Foundation.NSRunLoopCommonModes
        )
        self._reset_timers[index] = timer

    def _handle_reset_copy(self, index: int) -> None:
        self._reset_timers.pop(index, None)
        if 0 <= index < len(self._cards):
            self._cards[index].copy_button.setTitle_("Copy")

    def _cancel_reset_timer_for(self, index: int) -> None:
        timer = self._reset_timers.pop(index, None)
        if timer is not None:
            timer.invalidate()

    def _cancel_reset_timers(self) -> None:
        for timer in self._reset_timers.values():
            timer.invalidate()
        self._reset_timers.clear()

    def _handle_window_will_close(self) -> None:
        if self._suppress_close_callback:
            return
        self._cancel_reset_timers()
        self._is_open = False
