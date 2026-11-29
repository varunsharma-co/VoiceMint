"""Native macOS AppKit Settings window with Application, History, and Clipboard Injection tabs."""

import logging
from collections.abc import Callable, Sequence

import AppKit
import Foundation
import objc

from history import HistoryEntry

from ._widgets import make_rounded_button
from .history_window import HistoryViewerWindow
from .settings import (
    SETTINGS_FIELDS,
    SettingsFormInput,
    SettingsSaveResult,
    SettingsValues,
)

_WINDOW_WIDTH = 440.0
_WINDOW_HEIGHT = 316.0
_FIELD_LABELS: dict[str, str] = {spec.key: spec.label for spec in SETTINGS_FIELDS}
_FIELD_TABS: dict[str, str] = {spec.key: spec.tab_id for spec in SETTINGS_FIELDS}


def _format_number(value: float) -> str:
    return f"{value:g}"


class _SettingsWindowDelegate(Foundation.NSObject):  # type: ignore[misc]
    """Objective-C delegate bridging Settings controls and window close."""

    def initWithOwner_(self, owner: "SettingsWindow") -> "_SettingsWindowDelegate | None":
        self = objc.super(_SettingsWindowDelegate, self).init()
        if self is None:
            return None
        self._owner = owner
        return self

    def onSave_(self, _sender: object) -> None:
        self._owner._handle_save()

    def onCancel_(self, _sender: object) -> None:
        self._owner._handle_cancel()

    def onViewHistory_(self, _sender: object) -> None:
        self._owner._handle_view_history()

    def windowWillClose_(self, _notification: object) -> None:
        self._owner._handle_window_will_close()


class SettingsWindow:
    """Dedicated native Cocoa Settings window with `NSTabView` and Save/Cancel actions."""

    def __init__(
        self,
        *,
        on_save: Callable[[SettingsFormInput], SettingsSaveResult],
        on_cancel: Callable[[], None] | None = None,
        on_open_history: Callable[[], Sequence[HistoryEntry]] | None = None,
        on_copy_history: Callable[[str], bool] | None = None,
        logger: logging.Logger | None = None,
    ) -> None:
        self._on_save = on_save
        self._on_cancel = on_cancel
        self._on_open_history = on_open_history
        self._on_copy_history = on_copy_history
        self._logger = logger

        self._delegate: _SettingsWindowDelegate | None = None
        self._app: AppKit.NSApplication | None = None
        self._floating = False
        self._window: AppKit.NSWindow | None = None
        self._history_window: HistoryViewerWindow | None = None
        self._tab_view: AppKit.NSTabView | None = None
        self._stt_provider_field: AppKit.NSTextField | None = None
        self._injection_method_field: AppKit.NSTextField | None = None
        self._silence_timeout_field: AppKit.NSTextField | None = None
        self._max_history_messages_field: AppKit.NSTextField | None = None
        self._history_save_interval_field: AppKit.NSTextField | None = None
        self._view_history_button: AppKit.NSButton | None = None
        self._ideal_flush_field: AppKit.NSTextField | None = None
        self._failsafe_multiplier_field: AppKit.NSTextField | None = None
        self._clipboard_restore_delay_field: AppKit.NSTextField | None = None
        self._error_label: AppKit.NSTextField | None = None
        self._save_button: AppKit.NSButton | None = None
        self._cancel_button: AppKit.NSButton | None = None
        self._is_open = False
        self._suppress_close_callback = False

    @property
    def is_open(self) -> bool:
        """Return whether the Settings window is currently open."""
        if self._window is None:
            return False
        return self._is_open and bool(self._window.isVisible())

    def open_with(
        self,
        values: SettingsValues,
        *,
        app: AppKit.NSApplication | None = None,
        floating: bool = False,
    ) -> None:
        """Populate controls from `values`, clear errors, and show the Settings window."""
        if self._window is None:
            self._build_window()
        assert self._window is not None

        self._populate_fields(values)
        self._clear_error()
        if self._tab_view is not None:
            self._tab_view.selectTabViewItemAtIndex_(0)

        self._app = app
        self._floating = floating
        level = (
            AppKit.NSFloatingWindowLevel if floating else AppKit.NSNormalWindowLevel
        )
        self._window.setLevel_(level)
        if not self._is_open:
            self._window.center()
        self._is_open = True
        self.focus(app=app)

    def focus(self, *, app: AppKit.NSApplication | None = None) -> None:
        """Bring the existing Settings window to the front without altering its draft."""
        if self._window is None:
            return
        self._window.makeKeyAndOrderFront_(None)
        if app is not None:
            app.activateIgnoringOtherApps_(True)

    def close(self) -> None:
        """Close the Settings window and any History Viewer without triggering cancel callbacks."""
        if self._history_window is not None:
            self._history_window.close()
        self._hide_window(notify_cancel=False)

    def _build_window(self) -> None:
        delegate = _SettingsWindowDelegate.alloc().initWithOwner_(self)
        assert delegate is not None
        self._delegate = delegate

        style = AppKit.NSWindowStyleMaskTitled | AppKit.NSWindowStyleMaskClosable
        rect = Foundation.NSMakeRect(0.0, 0.0, _WINDOW_WIDTH, _WINDOW_HEIGHT)
        window = AppKit.NSWindow.alloc().initWithContentRect_styleMask_backing_defer_(
            rect,
            style,
            AppKit.NSBackingStoreBuffered,
            False,
        )
        window.setTitle_("VoiceMint Settings")
        window.setReleasedWhenClosed_(False)
        window.setHidesOnDeactivate_(False)
        window.setDelegate_(delegate)

        content = window.contentView()
        assert content is not None

        tab_view = AppKit.NSTabView.alloc().initWithFrame_(
            Foundation.NSMakeRect(20.0, 112.0, _WINDOW_WIDTH - 40.0, 184.0)
        )
        content_size = tab_view.contentRect().size

        app_tab, app_fields = _build_form_tab(
            content_size.width,
            content_size.height,
            rows=(
                ("STT Provider", False),
                ("Injection Method", False),
                (_FIELD_LABELS["silence_timeout_seconds"], True),
            ),
        )
        self._stt_provider_field, self._injection_method_field, self._silence_timeout_field = (
            app_fields
        )
        app_item = AppKit.NSTabViewItem.alloc().initWithIdentifier_("application")
        app_item.setLabel_("Application")
        app_item.setView_(app_tab)
        tab_view.addTabViewItem_(app_item)

        history_tab, history_fields = _build_form_tab(
            content_size.width,
            content_size.height,
            rows=(
                (_FIELD_LABELS["max_history_messages"], True),
                (_FIELD_LABELS["history_save_interval_minutes"], True),
            ),
        )
        self._max_history_messages_field, self._history_save_interval_field = history_fields
        history_button_width = 190.0
        view_history_button = make_rounded_button(
            "View Last 3 Messages",
            max(12.0, float(content_size.width) - history_button_width - 14.0),
            18.0,
            history_button_width,
            32.0,
            delegate,
            "onViewHistory:",
        )
        view_history_button.setEnabled_(self._on_open_history is not None)
        history_tab.addSubview_(view_history_button)
        self._view_history_button = view_history_button
        history_item = AppKit.NSTabViewItem.alloc().initWithIdentifier_("history")
        history_item.setLabel_("History")
        history_item.setView_(history_tab)
        tab_view.addTabViewItem_(history_item)

        clipboard_tab, clipboard_fields = _build_form_tab(
            content_size.width,
            content_size.height,
            rows=(
                (_FIELD_LABELS["ideal_flush_word_count"], True),
                (_FIELD_LABELS["failsafe_flush_multiplier"], True),
                (_FIELD_LABELS["clipboard_restore_delay_sec"], True),
            ),
        )
        (
            self._ideal_flush_field,
            self._failsafe_multiplier_field,
            self._clipboard_restore_delay_field,
        ) = clipboard_fields
        clipboard_item = AppKit.NSTabViewItem.alloc().initWithIdentifier_("clipboard_injection")
        clipboard_item.setLabel_("Clipboard Injection")
        clipboard_item.setView_(clipboard_tab)
        tab_view.addTabViewItem_(clipboard_item)

        content.addSubview_(tab_view)
        self._tab_view = tab_view

        error_label = AppKit.NSTextField.wrappingLabelWithString_("")
        error_label.setFrame_(
            Foundation.NSMakeRect(20.0, 54.0, _WINDOW_WIDTH - 40.0, 50.0)
        )
        error_label.setFont_(AppKit.NSFont.systemFontOfSize_(11.0))
        error_label.setTextColor_(AppKit.NSColor.systemRedColor())
        error_label.setHidden_(True)
        content.addSubview_(error_label)
        self._error_label = error_label

        save_button = make_rounded_button(
            "Save",
            _WINDOW_WIDTH - 20.0 - 92.0,
            16.0,
            92.0,
            32.0,
            delegate,
            "onSave:",
            key_equivalent="\r",
        )
        cancel_button = make_rounded_button(
            "Cancel",
            _WINDOW_WIDTH - 20.0 - 92.0 - 10.0 - 92.0,
            16.0,
            92.0,
            32.0,
            delegate,
            "onCancel:",
            key_equivalent="\x1b",
        )
        content.addSubview_(cancel_button)
        content.addSubview_(save_button)
        self._cancel_button = cancel_button
        self._save_button = save_button
        window.recalculateKeyViewLoop()
        self._window = window

    def _populate_fields(self, values: SettingsValues) -> None:
        if self._stt_provider_field is not None:
            self._stt_provider_field.setStringValue_(values.stt_provider)
        if self._injection_method_field is not None:
            self._injection_method_field.setStringValue_(values.injection_method)
        if self._silence_timeout_field is not None:
            self._silence_timeout_field.setStringValue_(
                _format_number(values.silence_timeout_seconds)
            )
        if self._max_history_messages_field is not None:
            self._max_history_messages_field.setStringValue_(
                str(values.max_history_messages)
            )
        if self._history_save_interval_field is not None:
            self._history_save_interval_field.setStringValue_(
                _format_number(values.history_save_interval_minutes)
            )
        if self._ideal_flush_field is not None:
            self._ideal_flush_field.setStringValue_(str(values.ideal_flush_word_count))
        if self._failsafe_multiplier_field is not None:
            self._failsafe_multiplier_field.setStringValue_(
                _format_number(values.failsafe_flush_multiplier)
            )
        if self._clipboard_restore_delay_field is not None:
            self._clipboard_restore_delay_field.setStringValue_(
                _format_number(values.clipboard_restore_delay_sec)
            )

    def _read_form_input(self) -> SettingsFormInput:
        return SettingsFormInput(
            silence_timeout_seconds=_read_field_value(self._silence_timeout_field),
            max_history_messages=_read_field_value(self._max_history_messages_field),
            history_save_interval_minutes=_read_field_value(
                self._history_save_interval_field
            ),
            ideal_flush_word_count=_read_field_value(self._ideal_flush_field),
            failsafe_flush_multiplier=_read_field_value(self._failsafe_multiplier_field),
            clipboard_restore_delay_sec=_read_field_value(
                self._clipboard_restore_delay_field
            ),
        )

    def _handle_save(self) -> None:
        result = self._on_save(self._read_form_input())
        if not result.ok:
            self._show_error(result.error_message or "Invalid settings.")
            self._focus_tab_for_errors(result.field_errors)
            return
        self._hide_window(notify_cancel=False)

    def _handle_cancel(self) -> None:
        self._hide_window(notify_cancel=True)

    def _handle_view_history(self) -> None:
        if self._on_open_history is None:
            return
        entries = self._on_open_history()
        if self._history_window is None:
            self._history_window = HistoryViewerWindow(
                on_copy=self._on_copy_history,
                logger=(
                    self._logger.getChild("history")
                    if self._logger is not None
                    else None
                ),
            )
        self._history_window.open_with(
            entries,
            app=self._app,
            floating=self._floating,
        )

    def _handle_window_will_close(self) -> None:
        if self._suppress_close_callback:
            return
        self._clear_error()
        self._is_open = False
        if self._on_cancel is not None:
            self._on_cancel()

    def _hide_window(self, *, notify_cancel: bool) -> None:
        self._clear_error()
        self._is_open = False
        if self._window is not None:
            self._suppress_close_callback = True
            try:
                self._window.orderOut_(None)
            finally:
                self._suppress_close_callback = False
        if notify_cancel and self._on_cancel is not None:
            self._on_cancel()

    def _show_error(self, message: str) -> None:
        if self._error_label is not None:
            self._error_label.setStringValue_(message)
            self._error_label.setHidden_(False)

    def _clear_error(self) -> None:
        if self._error_label is not None:
            self._error_label.setStringValue_("")
            self._error_label.setHidden_(True)

    def _focus_tab_for_errors(self, field_errors: dict[str, str]) -> None:
        if self._tab_view is None or not field_errors:
            return
        selected = self._tab_view.selectedTabViewItem()
        current_id = str(selected.identifier()) if selected is not None else ""
        error_tabs = [_FIELD_TABS[key] for key in field_errors if key in _FIELD_TABS]
        if not error_tabs or current_id in error_tabs:
            return
        index = self._tab_view.indexOfTabViewItemWithIdentifier_(error_tabs[0])
        if index != Foundation.NSNotFound:
            self._tab_view.selectTabViewItemAtIndex_(index)


def _read_field_value(field: AppKit.NSTextField | None) -> str:
    return str(field.stringValue()) if field is not None else ""


def _build_form_tab(
    width: float,
    height: float,
    *,
    rows: tuple[tuple[str, bool], ...],
) -> tuple[AppKit.NSView, list[AppKit.NSTextField]]:
    container = AppKit.NSView.alloc().initWithFrame_(
        Foundation.NSMakeRect(0.0, 0.0, width, height)
    )
    fields: list[AppKit.NSTextField] = []
    row_height = 24.0
    row_spacing = 36.0
    top_y = max(height - 34.0, (len(rows) - 1) * row_spacing + 12.0)
    label_width = 195.0
    field_x = label_width + 16.0
    field_width = max(width - field_x - 14.0, 110.0)

    for index, (title, editable) in enumerate(rows):
        y = top_y - (index * row_spacing)
        label = AppKit.NSTextField.labelWithString_(title)
        label.setFrame_(Foundation.NSMakeRect(12.0, y + 2.0, label_width, 20.0))
        label.setAlignment_(AppKit.NSTextAlignmentRight)
        container.addSubview_(label)

        field = AppKit.NSTextField.alloc().initWithFrame_(
            Foundation.NSMakeRect(field_x, y, field_width, row_height)
        )
        field.setBezeled_(True)
        field.setDrawsBackground_(True)
        field.setEditable_(editable)
        field.setSelectable_(editable)
        field.setEnabled_(editable)
        container.addSubview_(field)
        fields.append(field)

    return container, fields
