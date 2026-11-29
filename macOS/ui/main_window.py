"""Native macOS AppKit main window and Cocoa event loop runner."""

import logging
import signal
import threading
from collections.abc import Callable, Sequence
from types import FrameType

import AppKit
import Foundation
import objc
from PyObjCTools import AppHelper

from history import HistoryEntry

from ._widgets import make_rounded_button
from .controller import SessionState
from .settings import SettingsFormInput, SettingsSaveResult, SettingsValues
from .settings_window import SettingsWindow

_STATE_APPEARANCE: dict[SessionState, tuple[str, Callable[[], AppKit.NSColor]]] = {
    SessionState.STOPPED: ("Stopped", AppKit.NSColor.systemRedColor),
    SessionState.CONNECTING: ("Connecting...", AppKit.NSColor.systemYellowColor),
    SessionState.LISTENING: ("Listening", AppKit.NSColor.systemGreenColor),
}


def dispatch_to_appkit_main(fn: Callable[[], None]) -> None:
    """Execute `fn` immediately on the Cocoa main thread, or schedule it there."""
    if AppKit.NSThread.isMainThread():
        fn()
    else:
        AppHelper.callAfter(fn)


class _WindowDelegate(Foundation.NSObject):  # type: ignore[misc]
    """Objective-C delegate bridging AppKit controls, window close, and SIGINT."""

    def initWithOwner_(self, owner: "MainWindow") -> "_WindowDelegate | None":
        self = objc.super(_WindowDelegate, self).init()
        if self is None:
            return None
        self._owner = owner
        return self

    def onStart_(self, _sender: object) -> None:
        self._owner._on_start()

    def onStop_(self, _sender: object) -> None:
        self._owner._on_stop()

    def onSettings_(self, _sender: object) -> None:
        self._owner._open_settings()

    def onToggleAlwaysOnTop_(self, sender: AppKit.NSButton) -> None:
        enabled = bool(sender.state() == AppKit.NSControlStateValueOn)
        self._owner.set_always_on_top(enabled)

    def onSignalTick_(self, _timer: object) -> None:
        self._owner._poll_sigint()

    def windowWillClose_(self, _notification: object) -> None:
        self._owner._shutdown_and_stop_loop()

    def applicationShouldTerminateAfterLastWindowClosed_(self, _app: object) -> bool:
        return True

    def applicationShouldTerminate_(self, _app: object) -> int:
        self._owner._shutdown_and_stop_loop()
        return int(AppKit.NSTerminateCancel)


class MainWindow:
    """Compact AppKit control window with status indicator, controls, and Always on Top."""

    def __init__(
        self,
        width: int,
        height: int,
        signal_poll_interval_seconds: float,
        logger: logging.Logger | None = None,
    ) -> None:
        self._width = width
        self._height = height
        self._signal_poll_interval_seconds = signal_poll_interval_seconds
        self._logger = logger
        self._on_start: Callable[[], None] = _noop
        self._on_stop: Callable[[], None] = _noop
        self._on_close: Callable[[], None] = _noop
        self._on_ready: Callable[[], None] | None = None
        self._on_open_settings: Callable[[], SettingsValues] | None = None
        self._on_save_settings: Callable[[SettingsFormInput], SettingsSaveResult] | None = None
        self._on_cancel_settings: Callable[[], None] | None = None
        self._on_open_history: Callable[[], Sequence[HistoryEntry]] | None = None
        self._on_copy_history: Callable[[str], bool] | None = None

        self._sigint_event = threading.Event()
        self._stopped_loop = False
        self._always_on_top = False
        self._delegate: _WindowDelegate | None = None
        self._app: AppKit.NSApplication | None = None
        self._window: AppKit.NSWindow | None = None
        self._settings_window: SettingsWindow | None = None
        self._indicator: AppKit.NSBox | None = None
        self._status_label: AppKit.NSTextField | None = None
        self._error_notice_label: AppKit.NSTextField | None = None
        self._start_button: AppKit.NSButton | None = None
        self._stop_button: AppKit.NSButton | None = None
        self._settings_button: AppKit.NSButton | None = None
        self._always_on_top_checkbox: AppKit.NSButton | None = None
        self._signal_timer: Foundation.NSTimer | None = None

    def bind_handlers(
        self,
        on_start: Callable[[], None],
        on_stop: Callable[[], None],
        on_close: Callable[[], None],
        on_ready: Callable[[], None] | None = None,
        on_open_settings: Callable[[], SettingsValues] | None = None,
        on_save_settings: Callable[[SettingsFormInput], SettingsSaveResult] | None = None,
        on_cancel_settings: Callable[[], None] | None = None,
        on_open_history: Callable[[], Sequence[HistoryEntry]] | None = None,
        on_copy_history: Callable[[str], bool] | None = None,
    ) -> None:
        """Attach controller callbacks for Start, Stop, Settings, History, and shutdown."""
        self._on_start = on_start
        self._on_stop = on_stop
        self._on_close = on_close
        self._on_ready = on_ready
        self._on_open_settings = on_open_settings
        self._on_save_settings = on_save_settings
        self._on_cancel_settings = on_cancel_settings
        self._on_open_history = on_open_history
        self._on_copy_history = on_copy_history
        if self._settings_button is not None:
            self._settings_button.setEnabled_(
                on_open_settings is not None and on_save_settings is not None
            )

    def render_state(self, state: SessionState) -> None:
        """Update status text, indicator color, and buttons without stealing focus."""
        label_text, color_fn = _STATE_APPEARANCE[state]
        if self._status_label is not None:
            self._status_label.setStringValue_(label_text)
        if self._indicator is not None:
            self._indicator.setFillColor_(color_fn())
        if self._start_button is not None:
            self._start_button.setEnabled_(state is SessionState.STOPPED)
        if self._stop_button is not None:
            self._stop_button.setEnabled_(state is not SessionState.STOPPED)
        if state is not SessionState.STOPPED and self._error_notice_label is not None:
            self._error_notice_label.setStringValue_("")
            self._error_notice_label.setHidden_(True)

    def set_always_on_top(self, enabled: bool) -> None:
        """Toggle floating window level without stealing focus from external apps."""
        self._apply_always_on_top(enabled)
        if self._logger is not None:
            self._logger.info("Always on Top %s", "enabled" if enabled else "disabled")

    def _apply_always_on_top(self, enabled: bool) -> None:
        self._always_on_top = enabled
        if self._always_on_top_checkbox is not None:
            state = (
                AppKit.NSControlStateValueOn if enabled else AppKit.NSControlStateValueOff
            )
            self._always_on_top_checkbox.setState_(state)
        if self._window is not None:
            level = (
                AppKit.NSFloatingWindowLevel if enabled else AppKit.NSNormalWindowLevel
            )
            self._window.setLevel_(level)

    def show_error(self, message: str) -> None:
        """Display an inline status notice and native error alert sheet without closing."""
        if self._error_notice_label is not None:
            self._error_notice_label.setStringValue_(message)
            self._error_notice_label.setHidden_(False)
        self._present_alert("VoiceMint Error", message)

    def show_warning(self, message: str) -> None:
        """Display a native warning alert sheet without closing."""
        self._present_alert("VoiceMint Warning", message)

    def _present_alert(self, title: str, message: str) -> None:
        alert = AppKit.NSAlert.alloc().init()
        alert.setAlertStyle_(AppKit.NSAlertStyleWarning)
        alert.setMessageText_(title)
        alert.setInformativeText_(message)
        alert.addButtonWithTitle_("OK")
        if self._window is not None:
            alert.beginSheetModalForWindow_completionHandler_(self._window, None)
        else:
            alert.runModal()

    def run(self) -> int:
        """Initialize Cocoa UI, run the NSApplication event loop, and exit cleanly."""
        self._stopped_loop = False
        self._sigint_event.clear()

        app = AppKit.NSApplication.sharedApplication()
        app.setActivationPolicy_(AppKit.NSApplicationActivationPolicyRegular)
        self._app = app

        window = self.prepare_window()
        delegate = self._delegate
        assert delegate is not None
        app.setDelegate_(delegate)
        app.setMainMenu_(_build_main_menu())

        previous_sigint = signal.getsignal(signal.SIGINT)
        signal.signal(signal.SIGINT, self._on_sigint)
        timer = Foundation.NSTimer.timerWithTimeInterval_target_selector_userInfo_repeats_(
            self._signal_poll_interval_seconds, delegate, "onSignalTick:", None, True
        )
        Foundation.NSRunLoop.currentRunLoop().addTimer_forMode_(
            timer, Foundation.NSRunLoopCommonModes
        )
        self._signal_timer = timer

        window.makeKeyAndOrderFront_(None)
        app.activateIgnoringOtherApps_(True)
        if self._on_ready is not None:
            AppHelper.callAfter(self._on_ready)
        try:
            app.run()
        finally:
            self._shutdown_and_stop_loop()
            signal.signal(signal.SIGINT, previous_sigint)
        return 0

    def _build_window(self, delegate: _WindowDelegate) -> AppKit.NSWindow:
        style = (
            AppKit.NSWindowStyleMaskTitled
            | AppKit.NSWindowStyleMaskClosable
            | AppKit.NSWindowStyleMaskMiniaturizable
        )
        rect = Foundation.NSMakeRect(0.0, 0.0, float(self._width), float(self._height))
        window = AppKit.NSWindow.alloc().initWithContentRect_styleMask_backing_defer_(
            rect,
            style,
            AppKit.NSBackingStoreBuffered,
            False,
        )
        window.setTitle_("VoiceMint")
        window.setReleasedWhenClosed_(False)
        window.setHidesOnDeactivate_(False)
        window.setLevel_(AppKit.NSNormalWindowLevel)
        window.setDelegate_(delegate)
        window.center()

        content = window.contentView()
        assert content is not None

        indicator = AppKit.NSBox.alloc().initWithFrame_(
            Foundation.NSMakeRect(76.0, float(self._height - 54), 14.0, 14.0)
        )
        indicator.setBoxType_(AppKit.NSBoxCustom)
        indicator.setBorderWidth_(0.0)
        indicator.setCornerRadius_(7.0)
        indicator.setFillColor_(AppKit.NSColor.systemRedColor())
        content.addSubview_(indicator)
        self._indicator = indicator

        status_label = AppKit.NSTextField.labelWithString_("Stopped")
        status_label.setFrame_(
            Foundation.NSMakeRect(98.0, float(self._height - 58), 140.0, 22.0)
        )
        status_label.setFont_(AppKit.NSFont.boldSystemFontOfSize_(15.0))
        content.addSubview_(status_label)
        self._status_label = status_label

        error_notice = AppKit.NSTextField.wrappingLabelWithString_("")
        error_notice.setFrame_(
            Foundation.NSMakeRect(20.0, float(self._height - 102), float(self._width - 40), 36.0)
        )
        error_notice.setFont_(AppKit.NSFont.systemFontOfSize_(11.0))
        error_notice.setTextColor_(AppKit.NSColor.systemRedColor())
        error_notice.setAlignment_(AppKit.NSTextAlignmentCenter)
        error_notice.setHidden_(True)
        content.addSubview_(error_notice)
        self._error_notice_label = error_notice

        button_x = float((self._width - 160) // 2)
        start_button = make_rounded_button(
            "Start", button_x, 154.0, 160.0, 32.0, delegate, "onStart:"
        )
        stop_button = make_rounded_button(
            "Stop", button_x, 112.0, 160.0, 32.0, delegate, "onStop:"
        )
        settings_button = make_rounded_button(
            "Settings", button_x, 70.0, 160.0, 32.0, delegate, "onSettings:"
        )
        settings_button.setEnabled_(
            self._on_open_settings is not None and self._on_save_settings is not None
        )

        always_on_top = AppKit.NSButton.checkboxWithTitle_target_action_(
            "Always on Top", delegate, "onToggleAlwaysOnTop:"
        )
        always_on_top.setFrame_(Foundation.NSMakeRect(button_x, 28.0, 160.0, 24.0))
        always_on_top.setState_(AppKit.NSControlStateValueOff)

        content.addSubview_(start_button)
        content.addSubview_(stop_button)
        content.addSubview_(settings_button)
        content.addSubview_(always_on_top)
        self._start_button = start_button
        self._stop_button = stop_button
        self._settings_button = settings_button
        self._always_on_top_checkbox = always_on_top
        return window

    def _open_settings(self) -> None:
        if self._on_open_settings is None or self._on_save_settings is None:
            return
        if self._settings_window is not None and self._settings_window.is_open:
            self._settings_window.focus(app=self._app)
            return
        values = self._on_open_settings()
        if self._settings_window is None:
            self._settings_window = SettingsWindow(
                on_save=self._on_save_settings,
                on_cancel=self._on_cancel_settings,
                on_open_history=self._on_open_history,
                on_copy_history=self._on_copy_history,
                logger=(
                    self._logger.getChild("settings")
                    if self._logger is not None
                    else None
                ),
            )
        self._settings_window.open_with(
            values,
            app=self._app,
            floating=self._always_on_top,
        )

    def prepare_window(self) -> AppKit.NSWindow:
        """Create and initialize the Cocoa main window without starting the run loop."""
        if self._window is not None:
            return self._window
        delegate = _WindowDelegate.alloc().initWithOwner_(self)
        assert delegate is not None
        self._delegate = delegate
        window = self._build_window(delegate)
        self._window = window
        self._apply_always_on_top(self._always_on_top)
        self.render_state(SessionState.STOPPED)
        return window

    def _on_sigint(self, _signum: int, _frame: FrameType | None) -> None:
        self._sigint_event.set()

    def _poll_sigint(self) -> None:
        if self._sigint_event.is_set():
            self._shutdown_and_stop_loop()

    def _shutdown_and_stop_loop(self) -> None:
        if self._stopped_loop:
            return
        self._stopped_loop = True

        if self._signal_timer is not None:
            self._signal_timer.invalidate()
            self._signal_timer = None

        if self._settings_window is not None:
            self._settings_window.close()

        self._on_close()

        if self._window is not None:
            self._window.orderOut_(None)

        if self._app is not None:
            self._app.stop_(None)
            # Cocoa checks stop_() only after processing an event; post a wakeup event.
            wakeup = AppKit.NSEvent.otherEventWithType_location_modifierFlags_timestamp_windowNumber_context_subtype_data1_data2_(
                AppKit.NSEventTypeApplicationDefined,
                Foundation.NSZeroPoint,
                0,
                0.0,
                0,
                None,
                0,
                0,
                0,
            )
            if wakeup is not None:
                self._app.postEvent_atStart_(wakeup, True)


def _build_main_menu() -> AppKit.NSMenu:
    menubar = AppKit.NSMenu.alloc().init()
    app_menu_item = AppKit.NSMenuItem.alloc().init()
    menubar.addItem_(app_menu_item)

    app_menu = AppKit.NSMenu.alloc().init()
    quit_item = AppKit.NSMenuItem.alloc().initWithTitle_action_keyEquivalent_(
        "Quit VoiceMint", "terminate:", "q"
    )
    app_menu.addItem_(quit_item)
    app_menu_item.setSubmenu_(app_menu)
    return menubar


def _noop() -> None:
    return
