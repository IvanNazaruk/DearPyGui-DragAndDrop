from __future__ import annotations

import ctypes
import os
import re
import sys
import threading
import warnings
from ctypes import byref
from typing import List, NamedTuple, Optional, Tuple, Union

from comtypes import COMError

from . import _ole
from ._ole import (CF_HDROP, CF_TEXT, CF_UNICODETEXT, DATADIR_GET, DVASPECT_CONTENT, FORMATETC, IEnumFORMATETC,
                   IStream, STGMEDIUM, TYMED_HGLOBAL, TYMED_ISTREAM, borrow_pointer, format_id, format_name,
                   kernel32, ole32)

Format = Union[int, str]  # format id (e.g. 13) or name (e.g. "CF_UNICODETEXT", "HTML Format")
_CHUNK = 1 << 20
_CACHE_LIMIT = 4 << 20  # bigger reads are not kept in memory


class FormatInfo(NamedTuple):
    name: str
    id: int
    tymed: int  # TYMED_* bit mask the source offers
    index: int  # FORMATETC.lindex, -1 = whole data


class DropURL(str):
    """A dropped link; `title` is the link text or page title when the source provides it."""
    title: Optional[str] = None


class DropHTML(str):
    """The dropped HTML fragment; `source_url` is the page it came from, `document` the full HTML."""
    source_url: Optional[str] = None
    document: Optional[str] = None


class VirtualFile:
    """A file that is not on disk (inside a zip, an image from a browser, an e-mail attachment).

    `name` may contain folders ("docs\\a.txt"); `size` is None when the source does not tell it.
    read() and save() work only inside the drag-and-drop callbacks.
    """

    def __init__(self, drop_data: "DropData", index: int, name: str, size: Optional[int], is_dir: bool):
        self._drop_data = drop_data
        self.index, self.name, self.size, self.is_dir = index, name, size, is_dir

    def __repr__(self):
        return "VirtualFile(%r, size=%r%s)" % (self.name, self.size, ", folder" if self.is_dir else "")

    def read(self, max_bytes: Optional[int] = None) -> Optional[bytes]:
        """The content, or None for folders and when the source cannot provide it."""
        if self.is_dir:
            return None
        return self._drop_data.get_bytes("FileContents", index=self.index, max_bytes=max_bytes)

    def save(self, folder: str) -> Optional[str]:
        """Save into `folder` keeping the sub folders of `name`; returns the path, or None on failure.

        The name is cleaned, so "..\\x" or "C:\\x" cannot write outside `folder`.
        Existing files are overwritten. The content is streamed, large files are fine.
        """
        path = os.path.join(folder, *_safe_parts(self.name, self.index))
        if self.is_dir:
            os.makedirs(path, exist_ok=True)
            return path
        os.makedirs(os.path.dirname(path), exist_ok=True)
        data_object = self._drop_data._object()
        with open(path, "wb") as file:
            ok = _copy_contents(data_object, format_id("FileContents"), self.index, file.write)
        if not ok:
            os.remove(path)
            return None
        return path


_RESERVED_NAMES = {"CON", "PRN", "AUX", "NUL"} | {"COM%d" % i for i in range(1, 10)} | {"LPT%d" % i for i in range(1, 10)}
_BAD_CHARACTERS = re.compile(r'[<>:"|?*\x00-\x1f]')


def _safe_parts(name: str, index: int) -> List[str]:
    parts = []
    for part in re.split(r"[\\/]+", name):
        part = _BAD_CHARACTERS.sub("_", part).rstrip(" .")
        if part in ("", ".", ".."):
            continue
        if part.split(".")[0].upper() in _RESERVED_NAMES:
            part = "_" + part
        parts.append(part)
    return parts or ["file%d" % index]


class DropDataWarning(RuntimeWarning):
    """Reading data from the drag source failed; the value is reported as missing (None)."""


class DropData:
    """Everything the drag source offers, valid from drag_enter until drop/drag_leave.

    Read it inside the drag-and-drop callbacks. Values read there stay available afterwards,
    except reads with `max_bytes`, FileContents and data larger than 4 MiB, which are not cached.
    """

    def __init__(self, data_object, address=None):
        self._data_object = data_object
        self._address = address
        self._thread = threading.get_ident()
        self._formats: Optional[List[FormatInfo]] = None
        self._cache = {}
        self._read_once = set()

    def _object(self):
        if self._data_object is None:
            raise RuntimeError("DropData can only be read inside drag-and-drop callbacks")
        if threading.get_ident() != self._thread:
            raise RuntimeError("DropData can only be read from the drag-and-drop callback thread")
        return self._data_object

    def _forget(self):
        """Drop may offer more than DragEnter did (delayed rendering): read everything again."""
        self._formats = None
        self._cache.clear()
        self._read_once.clear()

    @property
    def formats(self) -> List[FormatInfo]:
        if self._formats is None:
            self._formats = _enum_formats(self._object())
        return list(self._formats)

    def _cached(self, key, compute):
        if key not in self._cache:
            self._object()
            self._cache[key] = compute()
        return self._cache[key]

    @property
    def files(self) -> Optional[List[str]]:
        """Paths of dropped files (CF_HDROP)."""
        files = self._cached("files", lambda: _files(self._object()))
        return None if files is None else list(files)

    @property
    def text(self) -> Optional[str]:
        """Plain text (CF_UNICODETEXT, or CF_TEXT in the system code page)."""
        return self._cached("text", self._read_text)

    @property
    def url(self) -> Optional[DropURL]:
        """A link dragged from a browser (UniformResourceLocatorW), with `.title` when known."""
        return self._cached("url", self._read_url)

    @property
    def html(self) -> Optional[DropHTML]:
        """The HTML fragment of a selection from a browser or an office app ("HTML Format")."""
        return self._cached("html", self._read_html)

    @property
    def virtual_files(self) -> List[VirtualFile]:
        """Files that are not on disk, in order; empty when there are none.

        Empty as well for real files (they are in `files`) and for the ".url" shortcut that
        browsers add to every dragged link (the link is in `url`).
        """
        return list(self._cached("virtual_files", self._read_virtual_files))

    def save_all(self, folder: str) -> List[str]:
        """Save every virtual file into `folder` (see VirtualFile.save); returns the saved paths."""
        saved = (file.save(folder) for file in self.virtual_files)
        return [path for path in saved if path is not None]

    def _read_virtual_files(self) -> List[VirtualFile]:
        if self.files or self.has("chromium/x-ignore-file-contents"):
            return []
        entries = _parse_descriptor(self.get_bytes("FileGroupDescriptorW"), wide=True)
        if entries is None:
            entries = _parse_descriptor(self.get_bytes("FileGroupDescriptor"), wide=False) or []
        result = [VirtualFile(self, index, name, size, is_dir) for index, (name, size, is_dir) in enumerate(entries)]
        if self.url is not None:  # the shortcut browsers add for a link, e.g. "Title.url"
            result = [file for file in result if not file.name.lower().endswith(".url")]
        return result

    def _decoded(self, clip_format: Format, encoding: str) -> Optional[str]:
        raw = self.get_bytes(clip_format)
        if raw is None:
            return None
        return _until_null(raw.decode(encoding, errors="replace"))

    def _read_text(self) -> Optional[str]:
        text = self._decoded(CF_UNICODETEXT, "utf-16-le")
        return text if text is not None else self._decoded(CF_TEXT, "mbcs")

    def _read_url(self) -> Optional[DropURL]:
        # "url\ntitle"; splitlines() would also split on U+2028 etc. inside the title
        moz = [line.rstrip("\r") for line in (self._decoded("text/x-moz-url", "utf-16-le") or "").split("\n")]
        address = (self._decoded("UniformResourceLocatorW", "utf-16-le")
                   or self._decoded("UniformResourceLocator", "mbcs")
                   or moz[0]).strip()
        if not address:
            return None
        url = DropURL(address)
        url.title = moz[1] if len(moz) > 1 and moz[1] else _shortcut_title(self.get_bytes("FileGroupDescriptorW"))
        return url

    def _read_html(self) -> Optional[DropHTML]:
        raw = self.get_bytes("HTML Format")
        if raw is not None:
            html = parse_cf_html(raw)
            if html:
                return html
        raw = self.get_bytes("text/html")  # Chromium/Firefox, usually UTF-16
        if raw is None:
            return None
        text = _decode_html_bytes(raw).strip()
        if not text:
            return None
        html = DropHTML(text)
        html.document = text
        return html

    def has(self, clip_format: Format, index: Optional[int] = None) -> bool:
        """True if get_bytes() can read the format (as HGLOBAL or IStream)."""
        data_object = self._object()
        clip_format = format_id(clip_format)
        for tymed in _TYMED_ATTEMPTS:
            fmt = FORMATETC(clip_format, None, DVASPECT_CONTENT, _default_index(clip_format, index), tymed)
            try:
                if data_object.QueryGetData(byref(fmt)) == 0:
                    return True
            except (COMError, OSError) as error:
                if not _retry_with_other_tymed(error):
                    return False
        return False

    def get_bytes(self, clip_format: Format, index: Optional[int] = None,
                  max_bytes: Optional[int] = None) -> Optional[bytes]:
        """Raw bytes of a format (HGLOBAL or IStream), or None if the source does not provide it.

        `index` selects one item of multi-item formats: "FileContents" holds the content of
        virtual files (files that are not on disk, e.g. inside a zip or images from a browser),
        one per index; their names are in "FileGroupDescriptorW".
        Default: 0 for FileContents, -1 (the whole data) for other formats.
        Complete reads up to 4 MiB are cached.
        """
        if max_bytes is not None and max_bytes < 0:
            raise ValueError("max_bytes must be >= 0")
        clip_format = format_id(clip_format)
        index = _default_index(clip_format, index)
        key = (clip_format, index)
        if key in self._cache:
            data = self._cache[key]
            return data if data is None or max_bytes is None else data[:max_bytes]
        data, rewound = _read_bytes(self._object(), clip_format, index, max_bytes)
        if not rewound and key in self._read_once:
            # The source returned the same stream again and it cannot seek: it continues
            # where the previous read stopped, so the data would be silently incomplete.
            _warn("reading %s again (the stream cannot be rewound)" % format_name(clip_format), None)
            return None
        self._read_once.add(key)
        if max_bytes is None and (data is None or len(data) <= _CACHE_LIMIT) \
                and clip_format != format_id("FileContents"):
            self._cache[key] = data
        return data


def _until_null(text: str) -> str:
    return text.split("\0", 1)[0]


def _default_index(clip_format: int, index: Optional[int]) -> int:
    if index is not None:
        return index
    return 0 if clip_format == format_id("FileContents") else -1


def _decode_html_bytes(raw: bytes) -> str:
    if raw.startswith(b"\xef\xbb\xbf"):
        return _until_null(raw[3:].decode("utf-8", errors="replace"))
    if raw.startswith(b"\xff\xfe"):
        return _until_null(raw[2:].decode("utf-16-le", errors="replace"))
    if raw.startswith(b"\xfe\xff"):
        return _until_null(raw[2:].decode("utf-16-be", errors="replace"))
    data = raw.rstrip(b"\0")
    if b"\0" not in data:  # UTF-16 almost always has NUL bytes; valid UTF-8 never has
        try:
            return data.decode("utf-8")
        except UnicodeDecodeError:  # e.g. UTF-16 CJK text without any ASCII
            pass
    return _until_null(raw.decode("utf-16-le", errors="replace"))


def _files(data_object) -> Optional[List[str]]:
    medium = _ole._get_hglobal(data_object, CF_HDROP)
    if medium is None:
        return None
    try:
        return _ole._read_files(medium.hGlobal)
    finally:
        ole32.ReleaseStgMedium(byref(medium))


_FILE_DESCRIPTOR_W_SIZE = 592
_FILE_NAME_OFFSET = 72


# FILEDESCRIPTORW / FILEDESCRIPTORA: dwFlags at 0, dwFileAttributes at 36, nFileSizeHigh/Low at 64/68,
# cFileName at 72 (260 WCHAR or CHAR):
# https://learn.microsoft.com/en-us/windows/win32/api/shlobj_core/ns-shlobj_core-filedescriptorw
_FILE_DESCRIPTOR_A_SIZE = 332
_FD_FILESIZE = 0x40
_FD_ATTRIBUTES = 0x04
_FILE_ATTRIBUTE_DIRECTORY = 0x10


def _parse_descriptor(descriptor: Optional[bytes], wide: bool):
    """[(name, size or None, is_dir)] from FileGroupDescriptor(W), or None if missing/broken."""
    if not descriptor or len(descriptor) < 4:
        return None
    record = _FILE_DESCRIPTOR_W_SIZE if wide else _FILE_DESCRIPTOR_A_SIZE
    count = int.from_bytes(descriptor[:4], "little")
    if count * record + 4 > len(descriptor):
        return None
    entries = []
    for i in range(count):
        raw = descriptor[4 + i * record:4 + (i + 1) * record]
        flags = int.from_bytes(raw[0:4], "little")
        attributes = int.from_bytes(raw[36:40], "little")
        size = (int.from_bytes(raw[64:68], "little") << 32) | int.from_bytes(raw[68:72], "little")
        name_bytes = raw[_FILE_NAME_OFFSET:]
        name = _until_null(name_bytes.decode("utf-16-le" if wide else "mbcs", errors="replace"))
        is_dir = bool(flags & _FD_ATTRIBUTES and attributes & _FILE_ATTRIBUTE_DIRECTORY)
        entries.append((name, size if flags & _FD_FILESIZE else None, is_dir))
    return entries


def _shortcut_title(descriptor: Optional[bytes]) -> Optional[str]:
    """Browsers add the link as a virtual "<title>.url" file."""
    if not descriptor or len(descriptor) < 4 + _FILE_DESCRIPTOR_W_SIZE:
        return None
    name = _until_null(descriptor[4 + _FILE_NAME_OFFSET:4 + _FILE_DESCRIPTOR_W_SIZE].decode("utf-16-le", "replace"))
    return name[:-4] if name.lower().endswith(".url") and len(name) > 4 else None


_HEADER_KEYS = (b"Version", b"StartHTML", b"EndHTML", b"StartFragment", b"EndFragment",
                b"StartSelection", b"EndSelection", b"SourceURL")
_HEADER_LINE = re.compile(rb"(%s):[^\r\n]*(\r\n|\r|\n)" % b"|".join(_HEADER_KEYS))
_HEADER_NUMBER = re.compile(rb"^(StartHTML|EndHTML|StartFragment|EndFragment):\s*(-?\d+)\s*$", re.M)
_SOURCE_URL = re.compile(rb"^SourceURL:\s*(.*?)\s*$", re.M)
_MARKERS = re.compile(rb"<!--\s*StartFragment\s*-->(.*?)<!--\s*EndFragment\s*-->", re.S)


def parse_cf_html(raw: bytes) -> DropHTML:
    """Parse CF_HTML: UTF-8 with a "Key:Value" header whose offsets are byte positions.

    https://learn.microsoft.com/en-us/windows/win32/dataxchg/html-clipboard-format
    The <!--StartFragment--> markers are preferred; offsets are used only when they look right,
    because some sources count characters instead of bytes.
    """
    raw = raw.split(b"\0", 1)[0]
    end_of_header = 0
    while True:  # only known header keys, so a body line like "Note: ..." is not eaten
        line = _HEADER_LINE.match(raw, end_of_header)
        if not line:
            break
        end_of_header = line.end()
    header, body = raw[:end_of_header], raw[end_of_header:]
    numbers = {key.decode(): int(value) for key, value in _HEADER_NUMBER.findall(header)}

    def offsets(start_key, end_key):
        start, end = numbers.get(start_key, -1), numbers.get(end_key, -1)
        if not end_of_header <= start <= end <= len(raw):
            return None
        part = raw[start:end]
        try:
            part.decode("utf-8")
        except UnicodeDecodeError:
            return None
        # A fragment sits between tags; a wrong (character) offset rarely lands next to them.
        before, after = raw[start - 1:start], raw[end:end + 1]
        if before not in (b">", b"\n", b"\r", b" ", b"\t", b"") or after not in (b"<", b"\n", b"\r", b" ", b"\t", b""):
            return None
        return part

    markers = _MARKERS.search(raw)
    fragment = markers.group(1) if markers else offsets("StartFragment", "EndFragment")
    if fragment is None:
        fragment = body
    document = offsets("StartHTML", "EndHTML")
    if document is None or not document.lstrip().startswith(b"<"):
        document = body

    html = DropHTML(fragment.decode("utf-8", errors="replace").strip())
    html.document = document.decode("utf-8", errors="replace")
    source = _SOURCE_URL.search(header)
    html.source_url = source.group(1).decode("utf-8", errors="replace") if source else None
    return html


_current: Optional[DropData] = None


def get_drop_data() -> Optional[DropData]:
    """The DropData of the drag in progress, or None outside of a drag.

    Call it from drag_enter/drag_over/drag_leave/drop callbacks.
    """
    return _current


def _begin(data_object, address=None):
    global _current
    if _current is not None and address is not None and _current._address == address:
        _current._forget()  # same object as in DragEnter
        return
    _end()
    if data_object is not None:
        _current = DropData(data_object, address)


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
    while True:
        fetched.value = 0
        try:
            if enum.Next(1, byref(fmt), byref(fetched)) != 0 or fetched.value != 1:
                break
        except (COMError, OSError) as error:
            _warn("listing formats", error)
            break
        if fmt.ptd:
            ole32.CoTaskMemFree(fmt.ptd)
        info = FormatInfo(format_name(fmt.cfFormat), fmt.cfFormat, fmt.tymed, fmt.lindex)
        if info not in result:  # Chromium lists some formats several times
            result.append(info)
    return result


# Some sources (Microsoft Office) reject a combined TYMED mask, so each medium is also tried alone.
_TYMED_ATTEMPTS = (TYMED_HGLOBAL | TYMED_ISTREAM, TYMED_HGLOBAL, TYMED_ISTREAM)
# No retry when the source is gone or busy; any other error may just mean "ask differently".
_FATAL_HRESULTS = {
    -2147417848,  # RPC_E_DISCONNECTED
    -2147418105,  # RPC_E_SERVER_DIED
    -2147418094,  # RPC_E_SERVER_DIED_DNE
    -2147418111,  # RPC_E_CALL_REJECTED
    -2147024882,  # E_OUTOFMEMORY
    -2147483638,  # E_PENDING
}


def _hresult(error: BaseException) -> Optional[int]:
    code = getattr(error, "hresult", None)
    if code is None:
        code = getattr(error, "winerror", None)
    if code is None and error.args and isinstance(error.args[0], int):
        code = error.args[0]
    if code is not None and code > 0x7FFFFFFF:
        code -= 1 << 32
    return code


def _retry_with_other_tymed(error: BaseException) -> bool:
    return _hresult(error) not in _FATAL_HRESULTS


def _get_medium(data_object, clip_format: int, index: int) -> Optional[STGMEDIUM]:
    for tymed in _TYMED_ATTEMPTS:
        fmt = FORMATETC(clip_format, None, DVASPECT_CONTENT, index, tymed)
        medium = STGMEDIUM()
        try:
            data_object.GetData(byref(fmt), byref(medium))
            return medium
        except (COMError, OSError) as error:
            if not _retry_with_other_tymed(error):
                return None
    return None


_PACKAGE_DIR = os.path.normcase(os.path.dirname(os.path.abspath(__file__)))


def _warn(action: str, error: Optional[BaseException]):
    """Warn with the location of the user's code, not of this package."""
    level, frame = 1, sys._getframe(0)
    while frame is not None and os.path.normcase(os.path.dirname(os.path.abspath(frame.f_code.co_filename))) == _PACKAGE_DIR:
        frame, level = frame.f_back, level + 1
    message = action + " failed" + ("" if error is None else ": %r" % (error,))
    warnings.warn(message, DropDataWarning, stacklevel=level)


def _read_bytes(data_object, clip_format: int, index: int, max_bytes: Optional[int]) -> Tuple[Optional[bytes], bool]:
    """(data, rewound): rewound is False when a stream could not be moved to its start."""
    medium = _get_medium(data_object, clip_format, index)
    if medium is None:
        return None, True
    try:
        if medium.tymed == TYMED_HGLOBAL and medium.hGlobal:
            return _read_hglobal(medium.hGlobal, max_bytes), True
        if medium.tymed == TYMED_ISTREAM and medium.hGlobal:
            try:
                return _read_stream(borrow_pointer(medium.hGlobal, IStream), max_bytes)
            except (COMError, OSError) as error:  # source crashed, E_PENDING, ...: partial data is useless
                _warn("reading %s" % format_name(clip_format), error)
                return None, True
        return None, True
    finally:
        ole32.ReleaseStgMedium(byref(medium))


def _copy_contents(data_object, clip_format: int, index: int, write) -> bool:
    """Stream a format into write() without holding it all in memory; False on failure."""
    medium = _get_medium(data_object, clip_format, index)
    if medium is None:
        return False
    try:
        if medium.tymed == TYMED_HGLOBAL and medium.hGlobal:
            write(_read_hglobal(medium.hGlobal, None))
            return True
        if medium.tymed == TYMED_ISTREAM and medium.hGlobal:
            try:
                _read_stream(borrow_pointer(medium.hGlobal, IStream), None, write)
                return True
            except (COMError, OSError) as error:
                _warn("reading %s" % format_name(clip_format), error)
        return False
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


def _read_stream(stream, max_bytes: Optional[int], write=None) -> Tuple[bytes, bool]:
    """Read from the start; with `write` the chunks go there instead of the result."""
    try:
        stream.Seek(0, 0, None)  # STREAM_SEEK_SET; some sources hand out a stream not at the start
        rewound = True
    except (COMError, OSError):
        rewound = False
    chunks = []
    total = 0
    buffer = ctypes.create_string_buffer(_CHUNK if max_bytes is None else max(1, min(_CHUNK, max_bytes)))
    read = ctypes.c_ulong()
    while max_bytes is None or total < max_bytes:
        want = len(buffer) if max_bytes is None else min(len(buffer), max_bytes - total)
        read.value = 0  # some sources do not set it at the end of the stream
        result = stream.Read(buffer, want, byref(read))
        count = min(read.value, want)
        if count:
            chunk = ctypes.string_at(buffer, count)
            if write is None:
                chunks.append(chunk)
            else:
                write(chunk)
            total += count
        if result != 0 or not count:  # S_FALSE = end of stream
            break
    return b"".join(chunks), rewound
