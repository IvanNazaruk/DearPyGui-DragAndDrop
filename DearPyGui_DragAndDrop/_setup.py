import ctypes
import os
import time
from ctypes import wintypes

import dearpygui.dearpygui as dpg

from . import tools
from ._ole import DropTarget, IDropTarget, ole32

hwnd = -1
_drop_target = None  # keeps the COM object alive


def _viewport_title():
    try:
        return dpg.get_viewport_title()
    except Exception:
        return None


def _pump_messages():
    user32 = ctypes.WinDLL("user32")
    msg = wintypes.MSG()
    while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
        user32.TranslateMessage(ctypes.byref(msg))
        user32.DispatchMessageW(ctypes.byref(msg))


def setup():
    global hwnd, _drop_target
    if hwnd != -1:
        return
    hwnd = 0
    while dpg.get_frame_count() == 0:
        time.sleep(0.1)

    hwnd = tools.get_hwnd_from_pid(os.getpid(), _viewport_title())

    # RegisterDragDrop needs OleInitialize (not just CoInitialize) and a thread
    # that pumps messages, otherwise drag sources hang:
    # https://learn.microsoft.com/en-us/windows/win32/api/ole2/nf-ole2-registerdragdrop
    ole32.OleInitialize(None)
    target = DropTarget(hwnd)
    ole32.RegisterDragDrop(hwnd, target.QueryInterface(IDropTarget))
    _drop_target = target
    _pump_messages()
