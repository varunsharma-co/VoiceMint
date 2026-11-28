"""macOS AppKit NSPasteboard, Quartz CGEvent, and Accessibility adapter."""

import ctypes
import ctypes.util

import AppKit
import Foundation
import objc
import Quartz

from .ports import PasteboardEntry, PasteboardItemSnapshot, PasteboardSnapshot

_CMD_V_KEYCODE: int = 0x09


def _general_pasteboard() -> AppKit.NSPasteboard:
    pasteboard = AppKit.NSPasteboard.generalPasteboard()
    if pasteboard is None:
        raise RuntimeError("NSPasteboard.generalPasteboard() is unavailable.")
    return pasteboard


class MacOSClipboardPort:
    """Native macOS pasteboard snapshot/restore, Quartz Cmd+V, and Accessibility port."""

    def __init__(self) -> None:
        library_path = (
            ctypes.util.find_library("ApplicationServices")
            or "/System/Library/Frameworks/ApplicationServices.framework/ApplicationServices"
        )
        framework = ctypes.CDLL(library_path)
        fn = framework.AXIsProcessTrusted
        fn.argtypes = []
        fn.restype = ctypes.c_bool
        self._ax_is_process_trusted = fn

    def is_accessibility_trusted(self) -> bool:
        """Query macOS `AXIsProcessTrusted()` live so System Settings changes apply immediately."""
        return bool(self._ax_is_process_trusted())

    def snapshot(self) -> PasteboardSnapshot:
        """Capture every pasteboard item and all its UTI data representations."""
        with objc.autorelease_pool():
            pasteboard = _general_pasteboard()
            raw_items = pasteboard.pasteboardItems() or ()
            items: list[PasteboardItemSnapshot] = []
            for item in raw_items:
                entries: list[PasteboardEntry] = []
                for uti in item.types() or ():
                    data = item.dataForType_(uti)
                    if data is not None:
                        entries.append(PasteboardEntry(uti=str(uti), data=bytes(data)))
                if entries:
                    items.append(PasteboardItemSnapshot(entries=tuple(entries)))
            return PasteboardSnapshot(items=tuple(items))

    def write_text(self, text: str) -> None:
        """Clear the pasteboard and write plain UTF-8 `text`."""
        with objc.autorelease_pool():
            pasteboard = _general_pasteboard()
            pasteboard.clearContents()
            ok = pasteboard.setString_forType_(text, AppKit.NSPasteboardTypeString)
            if not ok:
                raise RuntimeError("Could not write payload string to NSPasteboard.")

    def restore(self, snapshot: PasteboardSnapshot) -> None:
        """Restore previously captured pasteboard items and types, or clear if empty."""
        with objc.autorelease_pool():
            pasteboard = _general_pasteboard()
            pasteboard.clearContents()
            if not snapshot.items:
                return
            ns_items: list[AppKit.NSPasteboardItem] = []
            for item_snapshot in snapshot.items:
                ns_item = AppKit.NSPasteboardItem.alloc().init()
                for entry in item_snapshot.entries:
                    ns_data = Foundation.NSData.dataWithBytes_length_(
                        entry.data, len(entry.data)
                    )
                    if ns_data is not None:
                        ns_item.setData_forType_(ns_data, entry.uti)
                ns_items.append(ns_item)
            if ns_items:
                ok = pasteboard.writeObjects_(ns_items)
                if not ok:
                    raise RuntimeError("Could not restore items to NSPasteboard.")

    def post_cmd_v(self) -> None:
        """Synthesize Cmd+V key down and key up events through Quartz HID tap."""
        source = Quartz.CGEventSourceCreate(Quartz.kCGEventSourceStateHIDSystemState)
        key_down = Quartz.CGEventCreateKeyboardEvent(source, _CMD_V_KEYCODE, True)
        key_up = Quartz.CGEventCreateKeyboardEvent(source, _CMD_V_KEYCODE, False)
        if key_down is None or key_up is None:
            raise RuntimeError("Could not create Quartz Cmd+V keyboard events.")
        Quartz.CGEventSetFlags(key_down, Quartz.kCGEventFlagMaskCommand)
        Quartz.CGEventSetFlags(key_up, Quartz.kCGEventFlagMaskCommand)
        Quartz.CGEventPost(Quartz.kCGHIDEventTap, key_down)
        Quartz.CGEventPost(Quartz.kCGHIDEventTap, key_up)
