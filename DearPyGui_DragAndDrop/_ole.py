"""Minimal OLE drag-and-drop bindings built on comtypes."""
from __future__ import annotations

import ctypes
from ctypes import POINTER, Structure, byref, c_int64, c_void_p, wintypes
from typing import List, Optional, Union

from comtypes import COMError, COMObject, GUID, HRESULT, IUnknown, STDMETHOD

from .main import DROPEFFECT, DragAndDrop, get_drop_effect, KEYSTATE

# --- Constants -------------------------------------------------------------------
# HRESULT codes (winerror.h), negative because HRESULT is signed 32-bit.
S_OK = 0
E_UNEXPECTED = -2147418113  # 0x8000FFFF
DV_E_FORMATETC = -2147221404  # 0x80040064, format not offered

# Clipboard formats:
# https://learn.microsoft.com/en-us/windows/win32/dataxchg/standard-clipboard-formats
CF_TEXT = 1  # ANSI, system code page
CF_UNICODETEXT = 13  # UTF-16 (only the clipboard synthesizes it from CF_TEXT, drag sources do not)
CF_HDROP = 15  # file paths
# Full content, not a thumbnail/icon:
# https://learn.microsoft.com/en-us/windows/win32/api/objidl/ne-objidl-dvaspect
DVASPECT_CONTENT = 1
# Storage medium of the data:
# https://learn.microsoft.com/en-us/windows/win32/api/objidl/ne-objidl-tymed
TYMED_HGLOBAL = 1
TYMED_ISTREAM = 4
DATADIR_GET = 1  # EnumFormatEtc: formats that can be read with GetData

# Names of the predefined formats; registered ones come from GetClipboardFormatNameW.
STANDARD_FORMATS = {
    1: "CF_TEXT", 2: "CF_BITMAP", 3: "CF_METAFILEPICT", 4: "CF_SYLK", 5: "CF_DIF",
    6: "CF_TIFF", 7: "CF_OEMTEXT", 8: "CF_DIB", 9: "CF_PALETTE", 10: "CF_PENDATA",
    11: "CF_RIFF", 12: "CF_WAVE", 13: "CF_UNICODETEXT", 14: "CF_ENHMETAFILE",
    15: "CF_HDROP", 16: "CF_LOCALE", 17: "CF_DIBV5",
}


# Requested format for IDataObject::GetData:
# https://learn.microsoft.com/en-us/windows/win32/api/objidl/ns-objidl-formatetc
class FORMATETC(Structure):
    _fields_ = [("cfFormat", wintypes.WORD),
                ("ptd", c_void_p),
                ("dwAspect", wintypes.DWORD),
                ("lindex", wintypes.LONG),
                ("tymed", wintypes.DWORD)]


# Filled by IDataObject::GetData, freed with ReleaseStgMedium:
# https://learn.microsoft.com/en-us/windows/win32/api/objidl/ns-objidl-ustgmedium-r1
class STGMEDIUM(Structure):
    _fields_ = [("tymed", wintypes.DWORD),
                ("hGlobal", c_void_p),  # union; only TYMED_HGLOBAL is used
                ("pUnkForRelease", c_void_p)]


# The dragged data: https://learn.microsoft.com/en-us/windows/win32/api/objidl/nn-objidl-idataobject
# Method order must match the vtable in objidl.h.
class IDataObject(IUnknown):
    _iid_ = GUID("{0000010E-0000-0000-C000-000000000046}")
    _methods_ = [
        STDMETHOD(HRESULT, "GetData", [POINTER(FORMATETC), POINTER(STGMEDIUM)]),
        STDMETHOD(HRESULT, "GetDataHere", [POINTER(FORMATETC), POINTER(STGMEDIUM)]),
        STDMETHOD(HRESULT, "QueryGetData", [POINTER(FORMATETC)]),
        STDMETHOD(HRESULT, "GetCanonicalFormatEtc", [POINTER(FORMATETC), POINTER(FORMATETC)]),
        STDMETHOD(HRESULT, "SetData", [POINTER(FORMATETC), POINTER(STGMEDIUM), wintypes.BOOL]),
        STDMETHOD(HRESULT, "EnumFormatEtc", [wintypes.DWORD, POINTER(c_void_p)]),
        STDMETHOD(HRESULT, "DAdvise", [POINTER(FORMATETC), wintypes.DWORD, c_void_p, POINTER(wintypes.DWORD)]),
        STDMETHOD(HRESULT, "DUnadvise", [wintypes.DWORD]),
        STDMETHOD(HRESULT, "EnumDAdvise", [POINTER(c_void_p)]),
    ]


# https://learn.microsoft.com/en-us/windows/win32/api/objidl/nn-objidl-ienumformatetc
class IEnumFORMATETC(IUnknown):
    _iid_ = GUID("{00000103-0000-0000-C000-000000000046}")
    _methods_ = [
        STDMETHOD(HRESULT, "Next", [wintypes.ULONG, POINTER(FORMATETC), POINTER(wintypes.ULONG)]),
        STDMETHOD(HRESULT, "Skip", [wintypes.ULONG]),
        STDMETHOD(HRESULT, "Reset", []),
        STDMETHOD(HRESULT, "Clone", [POINTER(c_void_p)]),
    ]


# Only the first methods of the vtable are declared (ISequentialStream::Read/Write, IStream::Seek):
# https://learn.microsoft.com/en-us/windows/win32/api/objidl/nn-objidl-istream
class IStream(IUnknown):
    _iid_ = GUID("{0000000C-0000-0000-C000-000000000046}")
    _methods_ = [
        STDMETHOD(HRESULT, "Read", [c_void_p, wintypes.ULONG, POINTER(wintypes.ULONG)]),
        STDMETHOD(HRESULT, "Write", [c_void_p, wintypes.ULONG, POINTER(wintypes.ULONG)]),
        STDMETHOD(HRESULT, "Seek", [c_int64, wintypes.DWORD, POINTER(ctypes.c_uint64)]),
    ]


# Implemented by DropTarget:
# https://learn.microsoft.com/en-us/windows/win32/api/oleidl/nn-oleidl-idroptarget
class IDropTarget(IUnknown):
    _iid_ = GUID("{00000122-0000-0000-C000-000000000046}")
    # pDataObj is a raw pointer to manage its refcount explicitly (see borrow_pointer).
    # POINTL is 8 bytes, passed by value.
    _methods_ = [
        STDMETHOD(HRESULT, "DragEnter", [c_void_p, wintypes.DWORD, c_int64, POINTER(wintypes.DWORD)]),
        STDMETHOD(HRESULT, "DragOver", [wintypes.DWORD, c_int64, POINTER(wintypes.DWORD)]),
        STDMETHOD(HRESULT, "DragLeave", []),
        STDMETHOD(HRESULT, "Drop", [c_void_p, wintypes.DWORD, c_int64, POINTER(wintypes.DWORD)]),
    ]


ole32 = ctypes.WinDLL("ole32")
kernel32 = ctypes.WinDLL("kernel32")
shell32 = ctypes.WinDLL("shell32")
user32 = ctypes.WinDLL("user32")

ole32.OleInitialize.argtypes = [c_void_p]
ole32.OleInitialize.restype = HRESULT
ole32.OleUninitialize.argtypes = []
ole32.OleUninitialize.restype = None
ole32.RegisterDragDrop.argtypes = [wintypes.HWND, c_void_p]
ole32.RegisterDragDrop.restype = HRESULT
ole32.RevokeDragDrop.argtypes = [wintypes.HWND]
ole32.RevokeDragDrop.restype = HRESULT
ole32.ReleaseStgMedium.argtypes = [POINTER(STGMEDIUM)]
ole32.ReleaseStgMedium.restype = None
ole32.CoTaskMemFree.argtypes = [c_void_p]
ole32.CoTaskMemFree.restype = None

kernel32.GlobalLock.argtypes = [c_void_p]
kernel32.GlobalLock.restype = c_void_p
kernel32.GlobalUnlock.argtypes = [c_void_p]
kernel32.GlobalUnlock.restype = wintypes.BOOL
kernel32.GlobalSize.argtypes = [c_void_p]
kernel32.GlobalSize.restype = ctypes.c_size_t

shell32.DragQueryFileW.argtypes = [c_void_p, wintypes.UINT, c_void_p, wintypes.UINT]
shell32.DragQueryFileW.restype = wintypes.UINT

user32.SetForegroundWindow.argtypes = [wintypes.HWND]
user32.SetForegroundWindow.restype = wintypes.BOOL
user32.GetClipboardFormatNameW.argtypes = [wintypes.UINT, wintypes.LPWSTR, ctypes.c_int]
user32.GetClipboardFormatNameW.restype = ctypes.c_int
user32.RegisterClipboardFormatW.argtypes = [wintypes.LPCWSTR]
user32.RegisterClipboardFormatW.restype = wintypes.UINT


def _get_hglobal(data_object, clip_format: int) -> Optional[STGMEDIUM]:
    fmt = FORMATETC(clip_format, None, DVASPECT_CONTENT, -1, TYMED_HGLOBAL)
    medium = STGMEDIUM()
    try:
        data_object.GetData(byref(fmt), byref(medium))
    except (COMError, OSError):
        return None
    if medium.tymed != TYMED_HGLOBAL or not medium.hGlobal:
        ole32.ReleaseStgMedium(byref(medium))
        return None
    return medium


def _read_files(hdrop: int) -> List[str]:
    # https://learn.microsoft.com/en-us/windows/win32/api/shellapi/nf-shellapi-dragqueryfilew
    # iFile=0xFFFFFFFF -> number of files; lpszFile=NULL -> path length without the null.
    files = []
    for i in range(shell32.DragQueryFileW(hdrop, 0xFFFFFFFF, None, 0)):
        length = shell32.DragQueryFileW(hdrop, i, None, 0)
        buffer = ctypes.create_unicode_buffer(length + 1)
        shell32.DragQueryFileW(hdrop, i, buffer, length + 1)
        files.append(buffer.value)
    return files


def _read_text(hglobal: int, unicode: bool) -> Optional[str]:
    pointer = kernel32.GlobalLock(hglobal)
    if not pointer:
        return None
    try:
        size = kernel32.GlobalSize(hglobal)
        if unicode:
            return ctypes.wstring_at(pointer, size // 2).split("\0", 1)[0]
        return ctypes.string_at(pointer, size).split(b"\0", 1)[0].decode("mbcs", errors="replace")
    finally:
        kernel32.GlobalUnlock(hglobal)


def get_data_from_dataObject(data_object) -> Union[None, str, List[str]]:
    """Return file paths (list of str) or text (str) from an IDataObject."""
    medium = _get_hglobal(data_object, CF_HDROP)
    if medium is not None:
        try:
            return _read_files(medium.hGlobal)
        finally:
            ole32.ReleaseStgMedium(byref(medium))

    for clip_format, unicode in ((CF_UNICODETEXT, True), (CF_TEXT, False)):
        medium = _get_hglobal(data_object, clip_format)
        if medium is not None:
            try:
                return _read_text(medium.hGlobal, unicode)
            finally:
                ole32.ReleaseStgMedium(byref(medium))
    return None


def format_name(clip_format: int) -> str:
    if clip_format in STANDARD_FORMATS:
        return STANDARD_FORMATS[clip_format]
    buffer = ctypes.create_unicode_buffer(256)
    if user32.GetClipboardFormatNameW(clip_format, buffer, 256):
        return buffer.value
    return "#%d" % clip_format


def format_id(clip_format: Union[int, str]) -> int:
    if isinstance(clip_format, bool) or not isinstance(clip_format, (int, str)):
        raise TypeError("format must be an int id or a str name, not %r" % (clip_format,))
    if isinstance(clip_format, str) and clip_format.startswith("#") and clip_format[1:].isdigit():
        clip_format = int(clip_format[1:])  # format_name() of a format without a name
    if isinstance(clip_format, int):
        if not 0 < clip_format <= 0xFFFF:  # FORMATETC.cfFormat is a WORD
            raise ValueError("format id out of range: %d" % clip_format)
        return clip_format
    for number, name in STANDARD_FORMATS.items():
        if name.lower() == clip_format.lower():
            return number
    if clip_format not in _registered:
        number = user32.RegisterClipboardFormatW(clip_format)
        if not number:  # empty or longer than 255 characters
            raise ValueError("invalid format name: %r" % (clip_format,))
        _registered[clip_format] = number
    return _registered[clip_format]


_registered = {}


def borrow_pointer(address: Optional[int], interface):
    """Wrap a borrowed COM pointer: comtypes calls Release() on garbage collection, so AddRef first."""
    if not address:
        return None
    pointer = ctypes.cast(address, POINTER(interface))
    pointer.AddRef()
    return pointer


def key_state_to_keys_list(key_state: int) -> List[KEYSTATE]:
    return [key for key in KEYSTATE if key_state & key]  # mouse button bits are ignored


class DropTarget(COMObject):
    _com_interfaces_ = [IDropTarget]

    def __init__(self, hwnd: Optional[int] = None):
        super().__init__()
        self.hwnd = hwnd

    @staticmethod
    def _choose_effect(allowed: int) -> int:
        """The target "must choose one of these effects or disable the drop" (IDropTarget docs)."""
        wanted = int(get_drop_effect())
        if wanted == DROPEFFECT.NONE:
            return DROPEFFECT.NONE
        if wanted & allowed:
            return wanted
        if allowed & DROPEFFECT.COPY:
            return DROPEFFECT.COPY
        return DROPEFFECT.NONE

    @classmethod
    def _set_effect(cls, pdwEffect):
        # pdwEffect: in = effects allowed by the source, out = the chosen one
        if pdwEffect:
            pdwEffect[0] = cls._choose_effect(pdwEffect[0])

    # pt (cursor position, POINTL) is unused:
    # https://learn.microsoft.com/en-us/windows/win32/api/oleidl/nf-oleidl-idroptarget-dragenter
    def DragEnter(self, this, pDataObj, grfKeyState, pt, pdwEffect):
        from . import _data
        if self.hwnd:
            user32.SetForegroundWindow(self.hwnd)
        data_object = borrow_pointer(pDataObj, IDataObject)
        _data._begin(data_object, pDataObj)
        try:
            data = get_data_from_dataObject(data_object) if data_object else None
            DragAndDrop._DragEnter(data, key_state_to_keys_list(grfKeyState))
            self._set_effect(pdwEffect)
        except BaseException:
            _data._end()  # Windows sends no DragLeave/Drop after a failed DragEnter
            raise
        return S_OK

    def DragOver(self, this, grfKeyState, pt, pdwEffect):
        DragAndDrop._DragOver(key_state_to_keys_list(grfKeyState))
        self._set_effect(pdwEffect)
        return S_OK

    def DragLeave(self, this):
        from . import _data
        try:
            DragAndDrop._DragLeave()
        finally:
            _data._end()
        return S_OK

    def Drop(self, this, pDataObj, grfKeyState, pt, pdwEffect):
        from . import _data
        data_object = borrow_pointer(pDataObj, IDataObject)
        _data._begin(data_object, pDataObj)
        try:
            data = get_data_from_dataObject(data_object) if data_object else None
            DragAndDrop._Drop(data, key_state_to_keys_list(grfKeyState))
        finally:
            _data._end()
        self._set_effect(pdwEffect)
        return S_OK
