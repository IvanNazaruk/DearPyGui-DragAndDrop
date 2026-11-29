from __future__ import annotations

import ctypes
from ctypes import wintypes
from typing import Optional

from ._ole import get_data_from_dataObject, key_state_to_keys_list  # noqa: F401 (public helpers)

user32 = ctypes.WinDLL("user32")
WNDENUMPROC = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
user32.EnumWindows.argtypes = [WNDENUMPROC, wintypes.LPARAM]
user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
user32.IsWindowVisible.argtypes = [wintypes.HWND]
user32.GetWindowTextLengthW.argtypes = [wintypes.HWND]
user32.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]


def _window_title(hwnd: int) -> str:
    length = user32.GetWindowTextLengthW(hwnd)
    buffer = ctypes.create_unicode_buffer(length + 1)
    user32.GetWindowTextW(hwnd, buffer, length + 1)
    return buffer.value


def get_hwnd_from_pid(pid: int, title: Optional[str] = None) -> int | None:
    """Return a top-level window of process `pid`.

    Preference: visible window with matching `title` > any visible window > any window.
    """
    candidates = []

    def callback(hwnd, _):
        window_pid = wintypes.DWORD()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(window_pid))
        if window_pid.value == pid:
            candidates.append(hwnd)
        return True

    user32.EnumWindows(WNDENUMPROC(callback), 0)
    visible = [hwnd for hwnd in candidates if user32.IsWindowVisible(hwnd)]
    if title is not None:
        for hwnd in visible:
            if _window_title(hwnd) == title:
                return hwnd
    if visible:
        return visible[0]
    return candidates[0] if candidates else None
