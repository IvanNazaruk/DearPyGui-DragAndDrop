from __future__ import annotations

import ctypes
import threading
from ctypes import byref
from typing import List, NamedTuple, Optional, Union

from comtypes import COMError

from . import _ole
from ._ole import (DATADIR_GET, DVASPECT_CONTENT, FORMATETC, IEnumFORMATETC, IStream, STGMEDIUM,
                   TYMED_HGLOBAL, TYMED_ISTREAM, borrow_pointer, format_id, format_name, kernel32, ole32)

Format = Union[int, str]  # format id (e.g. 13) or name (e.g. "CF_UNICODETEXT", "HTML Format")
_CHUNK = 1 << 20


class FormatInfo(NamedTuple):
    name: str
    id: int
    tymed: int  # TYMED_* bit mask the source offers
    index: int  # FORMATETC.lindex, -1 = whole data


class DropData:
    """Everything the drag source offers. Only usable inside drag-and-drop callbacks.

    Values already read (e.g. `formats`) stay available after the callback returns.
    """

    def __init__(self, data_object):
        self._data_object = data_object
        self._thread = threading.get_ident()
        self._formats: Optional[List[FormatInfo]] = None

    def _object(self):
        if self._data_object is None:
            raise RuntimeError("DropData can only be read inside drag-and-drop callbacks")
        if threading.get_ident() != self._thread:
            raise RuntimeError("DropData can only be read from the drag-and-drop callback thread")
        return self._data_object

    @property
    def formats(self) -> List[FormatInfo]:
        if self._formats is None:
            self._formats = _enum_formats(self._object())
        return self._formats

    def has(self, clip_format: Format) -> bool:
        fmt = FORMATETC(format_id(clip_format), None, DVASPECT_CONTENT, -1, TYMED_HGLOBAL | TYMED_ISTREAM)
        try:
            return self._object().QueryGetData(byref(fmt)) == 0
        except (COMError, OSError):
            return False

    def get_bytes(self, clip_format: Format, index: int = -1, max_bytes: Optional[int] = None) -> Optional[bytes]:
        """Raw bytes of a format (HGLOBAL or IStream), or None if the source does not provide it.

        `index` selects one item of multi-item formats, e.g. FileContents of the n-th virtual file.
        """
        return _read_bytes(self._object(), format_id(clip_format), index, max_bytes)


_current: Optional[DropData] = None


def get_drop_data() -> Optional[DropData]:
    """The DropData of the drag in progress, or None outside of a drag.

    Call it from drag_enter/drag_over/drag_leave/drop callbacks.
    """
    return _current


def _begin(data_object):
    global _current
    _end()
    if data_object is not None:
        _current = DropData(data_object)


def _end():
    global _current
    if _current is not None:
        _current._data_object = None  # releases our COM reference
        _current = None


def _enum_formats(data_object) -> List[FormatInfo]:
    raw = ctypes.c_void_p()
    try:
        data_object.EnumFormatEtc(DATADIR_GET, byref(raw))
    except (COMError, OSError):
        return []
    if not raw.value:
        return []
    enum = ctypes.cast(raw, ctypes.POINTER(IEnumFORMATETC))  # we own this reference
    result = []
    fmt = FORMATETC()
    fetched = ctypes.c_ulong()
    while enum.Next(1, byref(fmt), byref(fetched)) == 0 and fetched.value == 1:
        if fmt.ptd:
            ole32.CoTaskMemFree(fmt.ptd)
        result.append(FormatInfo(format_name(fmt.cfFormat), fmt.cfFormat, fmt.tymed, fmt.lindex))
    return result


def _read_bytes(data_object, clip_format: int, index: int, max_bytes: Optional[int]) -> Optional[bytes]:
    fmt = FORMATETC(clip_format, None, DVASPECT_CONTENT, index, TYMED_HGLOBAL | TYMED_ISTREAM)
    medium = STGMEDIUM()
    try:
        data_object.GetData(byref(fmt), byref(medium))
    except (COMError, OSError):
        return None
    try:
        if medium.tymed == TYMED_HGLOBAL and medium.hGlobal:
            return _read_hglobal(medium.hGlobal, max_bytes)
        if medium.tymed == TYMED_ISTREAM and medium.hGlobal:
            return _read_stream(borrow_pointer(medium.hGlobal, IStream), max_bytes)
        return None
    finally:
        ole32.ReleaseStgMedium(byref(medium))


def _read_hglobal(hglobal: int, max_bytes: Optional[int]) -> bytes:
    pointer = kernel32.GlobalLock(hglobal)
    if not pointer:
        return b""
    try:
        size = kernel32.GlobalSize(hglobal)
        if max_bytes is not None:
            size = min(size, max_bytes)
        return ctypes.string_at(pointer, size)
    finally:
        kernel32.GlobalUnlock(hglobal)


def _read_stream(stream, max_bytes: Optional[int]) -> bytes:
    try:
        stream.Seek(0, 0, None)  # STREAM_SEEK_SET; some sources hand out a stream not at the start
    except (COMError, OSError):
        pass
    chunks = []
    total = 0
    buffer = ctypes.create_string_buffer(_CHUNK)
    read = ctypes.c_ulong()
    while max_bytes is None or total < max_bytes:
        want = _CHUNK if max_bytes is None else min(_CHUNK, max_bytes - total)
        stream.Read(buffer, want, byref(read))
        if not read.value:
            break
        chunks.append(buffer.raw[:read.value])
        total += read.value
    return b"".join(chunks)
