"""Right Ctrl + Right Shift toggles the right-to-left view, as those keys
switch direction elsewhere in Windows.

A Sublime keymap cannot bind modifiers alone, nor tell right from left, so
this asks Windows for the state of the keys. It only looks while Sublime is the
window in front, never stores or sends anything, and does not hook the
keyboard. Windows only; elsewhere this file does nothing.
"""

import os
import threading

import sublime

from .lib.key_chord import Chord

SETTINGS_FILE = "ArabicRTL.sublime-settings"
SETTING = "rtl_toggle_right_ctrl_shift"

RIGHT_SHIFT, RIGHT_CTRL = 0xA1, 0xA3
# the generic codes for shift and ctrl are down whenever the right ones are
IGNORED = (0x10, 0x11, RIGHT_SHIFT, RIGHT_CTRL)
OTHER_KEYS = [code for code in range(0x01, 0xFF) if code not in IGNORED]

POLL_SECONDS = 0.02
IDLE_SECONDS = 0.25

_stop = None


def _toggle():
    view = sublime.active_window().active_view()
    if view is not None:
        view.run_command("rtl_toggle")


def _watch(stop, user32, sublime_pid):
    import ctypes
    pid = ctypes.c_ulong()

    def down(code):
        return bool(user32.GetAsyncKeyState(code) & 0x8000)

    def others():
        return any(down(code) for code in OTHER_KEYS)

    chord = Chord()
    wait = POLL_SECONDS
    while not stop.wait(wait):
        user32.GetWindowThreadProcessId(user32.GetForegroundWindow(),
                                        ctypes.byref(pid))
        if pid.value != sublime_pid:
            chord = Chord()
            wait = IDLE_SECONDS
            continue
        wait = POLL_SECONDS
        if chord.feed(down(RIGHT_CTRL), down(RIGHT_SHIFT), others):
            sublime.set_timeout(_toggle, 0)


def _apply_setting():
    global _stop
    wanted = sublime.load_settings(SETTINGS_FILE).get(SETTING, True)
    if wanted and _stop is None:
        import ctypes
        from ctypes import wintypes
        user32 = ctypes.WinDLL("user32")
        user32.GetForegroundWindow.restype = wintypes.HWND
        user32.GetWindowThreadProcessId.argtypes = [
            wintypes.HWND, ctypes.POINTER(ctypes.c_ulong)]
        user32.GetAsyncKeyState.argtypes = [ctypes.c_int]
        user32.GetAsyncKeyState.restype = ctypes.c_short
        _stop = threading.Event()
        # plugins run in a helper process that Sublime itself starts
        threading.Thread(target=_watch, args=(_stop, user32, os.getppid()),
                         daemon=True).start()
    elif not wanted and _stop is not None:
        _stop.set()
        _stop = None


def plugin_loaded():
    if sublime.platform() != "windows":
        return
    sublime.load_settings(SETTINGS_FILE).add_on_change(SETTING, _apply_setting)
    _apply_setting()


def plugin_unloaded():
    global _stop
    if sublime.platform() == "windows":
        sublime.load_settings(SETTINGS_FILE).clear_on_change(SETTING)
    if _stop is not None:
        _stop.set()
        _stop = None
