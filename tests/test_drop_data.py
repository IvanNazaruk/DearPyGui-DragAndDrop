import ctypes
import gc
import logging
import os
import threading
import zipfile
from ctypes import POINTER, byref, c_void_p, wintypes

import dearpygui.dearpygui as dpg
import pytest
from comtypes import COMObject, GUID, HRESULT

import DearPyGui_DragAndDrop as dpg_dnd
from DearPyGui_DragAndDrop._data import parse_cf_html
from DearPyGui_DragAndDrop._ole import (DVASPECT_CONTENT, FORMATETC, STGMEDIUM, TYMED_HGLOBAL, TYMED_ISTREAM,
                                        DropTarget, IDataObject, IDropTarget, IStream, format_id)
from test_drop_target import ALL_EFFECTS, address, kernel32, shell_data_object

shell32 = ctypes.WinDLL("shell32")
shell32.SHCreateDataObject.argtypes = [c_void_p, wintypes.UINT, c_void_p, c_void_p, POINTER(GUID), POINTER(c_void_p)]
shell32.SHCreateDataObject.restype = HRESULT
shlwapi = ctypes.WinDLL("shlwapi")
shlwapi.SHCreateMemStream.argtypes = [c_void_p, wintypes.UINT]
shlwapi.SHCreateMemStream.restype = c_void_p


# ---------- helpers ----------
def hglobal(raw):
    handle = kernel32.GlobalAlloc(0x0002, max(len(raw), 1))  # GMEM_MOVEABLE
    pointer = kernel32.GlobalLock(handle)
    ctypes.memmove(pointer, raw, len(raw))
    kernel32.GlobalUnlock(handle)
    return handle


def make_data_object(formats):
    """Generic shell IDataObject; formats: {name_or_id: bytes, or ("stream", bytes)}."""
    raw = c_void_p()
    shell32.SHCreateDataObject(None, 0, None, None, byref(IDataObject._iid_), byref(raw))
    data_object = ctypes.cast(raw, POINTER(IDataObject))
    for name, value in formats.items():
        medium = STGMEDIUM()
        if isinstance(value, tuple):
            payload = value[1]
            medium.tymed = TYMED_ISTREAM
            medium.hGlobal = shlwapi.SHCreateMemStream(payload, len(payload))
        else:
            medium.tymed = TYMED_HGLOBAL
            medium.hGlobal = hglobal(value)
        fmt = FORMATETC(format_id(name), None, DVASPECT_CONTENT, -1, medium.tymed)
        data_object.SetData(byref(fmt), byref(medium), True)  # data object takes ownership
    return data_object


@pytest.fixture(scope="module", autouse=True)
def dpg_context():
    dpg.create_context()
    yield
    dpg.destroy_context()


@pytest.fixture
def target():
    return DropTarget().QueryInterface(IDropTarget)


@pytest.fixture
def on_drop():
    """Runs a function inside the drop callback and returns what it returned."""
    results = []

    def run(target, data_object, func):
        class Probe(dpg_dnd.DragAndDrop):
            def Drop(self, data, keys):
                results.append(func(dpg_dnd.get_drop_data()))

        probe = Probe()
        try:
            target.Drop(address(data_object), 0, 0, byref(wintypes.DWORD(ALL_EFFECTS)))
        finally:
            probe.unsubscribe()
        return results.pop()

    return run


# ---------- tests ----------
HTML = b"Version:0.9\r\nStartHTML:-1\r\n<b>hi</b>\0"


def test_formats_and_has(target, on_drop):
    data_object = make_data_object({"CF_UNICODETEXT": "hi\0".encode("utf-16-le"), "HTML Format": HTML})
    formats, has_html, has_png = on_drop(target, data_object, lambda d: (d.formats, d.has("HTML Format"), d.has("PNG")))
    names = [f.name for f in formats]
    assert "CF_UNICODETEXT" in names and "HTML Format" in names
    assert has_html and not has_png
    html = next(f for f in formats if f.name == "HTML Format")
    assert html.id == format_id("HTML Format") and html.tymed & TYMED_HGLOBAL


def test_get_bytes_hglobal_and_by_id(target, on_drop):
    data_object = make_data_object({"HTML Format": HTML, 13: "x\0".encode("utf-16-le")})
    by_name, by_id, missing, limited = on_drop(target, data_object, lambda d: (
        d.get_bytes("HTML Format"), d.get_bytes(13), d.get_bytes("PNG"), d.get_bytes("HTML Format", max_bytes=7)))
    assert by_name.startswith(HTML)  # HGLOBAL may be rounded up in size
    assert by_id.startswith("x\0".encode("utf-16-le"))
    assert missing is None
    assert limited == HTML[:7]


def test_get_bytes_istream_read_twice(target, on_drop):
    payload = bytes(range(256)) * 9000  # > 1 MiB chunk
    data_object = make_data_object({"Custom Stream Format": ("stream", payload)})
    first, second, head = on_drop(target, data_object, lambda d: (
        d.get_bytes("Custom Stream Format"), d.get_bytes("Custom Stream Format"),
        d.get_bytes("Custom Stream Format", max_bytes=10)))
    assert first == payload and second == payload
    assert head == payload[:10]


def test_drop_data_only_inside_callbacks(target, on_drop):
    data_object = make_data_object({"HTML Format": HTML})
    drop_data = on_drop(target, data_object, lambda d: (d.formats, d)[1])
    assert dpg_dnd.get_drop_data() is None
    assert any(f.name == "HTML Format" for f in drop_data.formats)  # cached value still available
    with pytest.raises(RuntimeError):
        drop_data.get_bytes("HTML Format")


def test_drop_data_wrong_thread(target, on_drop):
    data_object = make_data_object({"HTML Format": HTML})

    def from_other_thread(d):
        errors = []
        thread = threading.Thread(target=lambda: errors.append(pytest.raises(RuntimeError, d.get_bytes, "HTML Format")))
        thread.start()
        thread.join()
        return errors

    assert len(on_drop(target, data_object, from_other_thread)) == 1


def test_drop_data_lifetime_enter_over_leave(target):
    data_object = make_data_object({"HTML Format": HTML})
    seen = []

    class Probe(dpg_dnd.DragAndDrop):
        def DragEnter(self, data, keys):
            seen.append(dpg_dnd.get_drop_data().has("HTML Format"))

        def DragOver(self, keys):
            seen.append(dpg_dnd.get_drop_data().has("HTML Format"))

        def DragLeave(self):
            seen.append(dpg_dnd.get_drop_data() is not None)

    probe = Probe()
    try:
        effect = wintypes.DWORD(ALL_EFFECTS)
        target.DragEnter(address(data_object), 0, 0, byref(effect))
        target.DragOver(0, 0, byref(effect))
        target.DragLeave()
    finally:
        probe.unsubscribe()
    assert seen == [True, True, True]
    assert dpg_dnd.get_drop_data() is None


def test_no_reference_leak(target, on_drop):
    data_object = make_data_object({"Custom Stream Format": ("stream", b"abc"), "HTML Format": HTML})
    for _ in range(200):
        on_drop(target, data_object, lambda d: (d.formats, d.get_bytes("Custom Stream Format"), d.get_bytes("HTML Format")))
    assert data_object.AddRef() == 2
    data_object.Release()


def test_file_inside_zip_is_virtual(tmp_path, target, on_drop):
    archive = tmp_path / "archive.zip"
    with zipfile.ZipFile(str(archive), "w") as zf:
        zf.writestr("inner.txt", "zip content")
    try:
        data_object = shell_data_object(str(archive / "inner.txt"))
    except OSError:
        pytest.skip("Explorer zip folder support is not available")
    names, content = on_drop(target, data_object, lambda d: ([f.name for f in d.formats], d.get_bytes("FileContents", index=0)))
    assert "FileGroupDescriptorW" in names and "CF_HDROP" not in names
    assert content == b"zip content"


# ---------- step 2: files, text, url, html ----------
def utf16(text):
    return (text + "\0").encode("utf-16-le")


def file_descriptor(name):
    record = bytearray(592)
    encoded = name.encode("utf-16-le")
    record[72:72 + len(encoded)] = encoded
    return (1).to_bytes(4, "little") + bytes(record)


def cf_html(fragment, source_url=None, version="0.9", width=8):
    pre = "<html><body>\r\n<!--StartFragment-->"
    post = "<!--EndFragment-->\r\n</body></html>"
    keys = ["Version:" + version, "StartHTML:{0}", "EndHTML:{1}", "StartFragment:{2}", "EndFragment:{3}"]
    if source_url:
        keys.append("SourceURL:" + source_url)
    template = "\r\n".join(keys) + "\r\n"
    placeholder = template.format(*["0" * width] * 4)
    start_html = len(placeholder.encode())
    start_fragment = start_html + len(pre.encode())
    end_fragment = start_fragment + len(fragment.encode())
    end_html = end_fragment + len(post.encode())
    numbers = [str(n).zfill(width) for n in (start_html, end_html, start_fragment, end_fragment)]
    return (template.format(*numbers) + pre + fragment + post).encode() + b"\0"


def test_text_and_files_properties(tmp_path, target, on_drop):
    data_object = make_data_object({"CF_UNICODETEXT": utf16("Γειά σου 🎉")})
    assert on_drop(target, data_object, lambda d: (d.text, d.files)) == ("Γειά σου 🎉", None)

    path = str(tmp_path / "a.txt")
    open(path, "w").close()
    assert on_drop(target, shell_data_object(path), lambda d: d.files) == [path]


def test_url_from_chromium_style_link(target, on_drop):
    data_object = make_data_object({
        "UniformResourceLocatorW": utf16("https://example.com/watch?v=1"),
        "UniformResourceLocator": b"https://example.com/watch?v=1\0",
        "FileGroupDescriptorW": file_descriptor("My video.url"),
        "CF_UNICODETEXT": utf16("https://example.com/watch?v=1"),
    })
    url, title, is_str = on_drop(target, data_object, lambda d: (d.url, d.url.title, isinstance(d.url, str)))
    assert url == "https://example.com/watch?v=1" and title == "My video" and is_str


def test_url_title_from_moz_url(target, on_drop):
    data_object = make_data_object({"text/x-moz-url": utf16("https://example.com/\nΠαράδειγμα σελίδας")})
    url = on_drop(target, data_object, lambda d: d.url)
    assert url == "https://example.com/" and url.title == "Παράδειγμα σελίδας"


def test_url_ansi_only_and_missing(target, on_drop):
    url = on_drop(target, make_data_object({"UniformResourceLocator": b"http://a.b/\0"}), lambda d: d.url)
    assert url == "http://a.b/" and url.title is None
    plain = make_data_object({"CF_UNICODETEXT": utf16("https://t.me/x")})  # Telegram: text only
    assert on_drop(target, plain, lambda d: d.url) is None


@pytest.mark.parametrize("version, width", [("0.9", 8), ("1.0", 10)])  # browsers / Telegram
def test_html_format(target, on_drop, version, width):
    raw = cf_html("<b>太字</b> テキスト", source_url="https://example.com/page", version=version, width=width)
    html = on_drop(target, make_data_object({"HTML Format": raw}), lambda d: d.html)
    assert html == "<b>太字</b> テキスト"
    assert html.source_url == "https://example.com/page"
    assert html.document.startswith("<html>") and "太字" in html.document


def test_html_wrong_offsets_fall_back_to_markers():
    raw = cf_html("<i>x</i>").replace(b"StartFragment:0000", b"StartFragment:9999")
    assert parse_cf_html(raw) == "<i>x</i>"
    assert parse_cf_html(b"Version:0.9\r\n<p>no offsets</p>\0") == "<p>no offsets</p>"


def test_html_from_text_html_utf16(target, on_drop):
    html = on_drop(target, make_data_object({"text/html": utf16('<a href="x">σύνδεσμος</a>')}), lambda d: d.html)
    assert html == '<a href="x">σύνδεσμος</a>' and html.source_url is None


def test_properties_are_cached_after_callback(target, on_drop):
    data_object = make_data_object({"CF_UNICODETEXT": utf16("cached")})
    drop_data = on_drop(target, data_object, lambda d: (d.text, d)[1])
    assert drop_data.text == "cached"  # read inside the callback
    with pytest.raises(RuntimeError):
        drop_data.url  # never read inside the callback


class StrictStreamDataObject(COMObject):
    """Like Microsoft Office: rejects a FORMATETC unless tymed is exactly TYMED_ISTREAM."""
    _com_interfaces_ = [IDataObject]

    def __init__(self, clip_format, payload):
        super().__init__()
        self.clip_format, self.payload = format_id(clip_format), payload

    def _accepts(self, fmt):
        return fmt.cfFormat == self.clip_format and fmt.tymed == TYMED_ISTREAM

    def QueryGetData(self, this, pformatetc):
        return 0 if self._accepts(pformatetc[0]) else -2147221399  # DV_E_TYMED

    def GetData(self, this, pformatetc, pmedium):
        if not self._accepts(pformatetc[0]):
            return -2147221399
        pmedium[0].tymed = TYMED_ISTREAM
        pmedium[0].hGlobal = shlwapi.SHCreateMemStream(self.payload, len(self.payload))
        pmedium[0].pUnkForRelease = None
        return 0


def test_source_that_rejects_combined_tymed(target, on_drop):
    png = b"\x89PNG\r\n\x1a\n" + b"x" * 100
    data_object = StrictStreamDataObject("PNG", png).QueryInterface(IDataObject)
    assert on_drop(target, data_object, lambda d: (d.has("PNG"), d.get_bytes("PNG"))) == (True, png)


# ---------- reading errors and caching ----------

LINE_SEPARATOR = "\N{LINE SEPARATOR}"


class FakeStream(COMObject):
    """IStream with configurable misbehaviour."""
    _com_interfaces_ = [IStream]

    def __init__(self, payload, fail_after=None, s_false_without_count=False, seekable=True):
        super().__init__()
        self.payload, self.pos = payload, 0
        self.fail_after, self.s_false_without_count, self.seekable = fail_after, s_false_without_count, seekable

    def Read(self, this, pv, cb, pcbRead):
        if self.fail_after is not None and self.pos >= self.fail_after:
            return -2147483638  # E_PENDING
        chunk = self.payload[self.pos:self.pos + cb]
        if self.fail_after is not None:
            chunk = chunk[:self.fail_after - self.pos]
        if not chunk and self.s_false_without_count:
            return 1  # S_FALSE, *pcbRead left untouched
        ctypes.memmove(pv, chunk, len(chunk))
        self.pos += len(chunk)
        if pcbRead:
            pcbRead[0] = len(chunk)
        return 0

    def Seek(self, this, move, origin, new_position):
        if not self.seekable:
            return -2147467263  # E_NOTIMPL
        self.pos = move
        return 0


class StreamDataObject(COMObject):
    _com_interfaces_ = [IDataObject]

    def __init__(self, clip_format, make_stream=None, stream=None):
        super().__init__()
        self.clip_format, self.make_stream, self.stream = format_id(clip_format), make_stream, stream

    def GetData(self, this, pformatetc, pmedium):
        if pformatetc[0].cfFormat != self.clip_format or not pformatetc[0].tymed & TYMED_ISTREAM:
            return -2147221404
        stream = self.make_stream() if self.make_stream else self.stream
        pointer = stream.QueryInterface(IStream)
        pointer.AddRef()  # the medium owns one reference
        pmedium[0].tymed = TYMED_ISTREAM
        pmedium[0].hGlobal = ctypes.cast(pointer, c_void_p).value
        pmedium[0].pUnkForRelease = None
        return 0


def stream_object(payload=b"0123456789" * 50, **kwargs):
    factory = lambda: FakeStream(payload, **kwargs)
    return payload, StreamDataObject("Custom Stream Format", make_stream=factory).QueryInterface(IDataObject)


def test_stream_error_midway_returns_none(target, on_drop):
    payload, data_object = stream_object(fail_after=6)
    with pytest.warns(dpg_dnd.DropDataWarning, match="reading Custom Stream Format failed"):
        assert on_drop(target, data_object, lambda d: d.get_bytes("Custom Stream Format")) is None


def test_stream_s_false_without_count_terminates(target, on_drop):
    payload, data_object = stream_object(s_false_without_count=True)
    limited, full = on_drop(target, data_object, lambda d: (
        d.get_bytes("Custom Stream Format", max_bytes=100), d.get_bytes("Custom Stream Format")))
    assert limited == payload[:100] and full == payload


def test_non_seekable_stream_read_twice_uses_cache(target, on_drop):
    payload = b"abc" * 10
    data_object = StreamDataObject("Custom Stream Format", stream=FakeStream(payload, seekable=False))
    data_object = data_object.QueryInterface(IDataObject)
    assert on_drop(target, data_object, lambda d: (d.get_bytes("Custom Stream Format"),
                                                   d.get_bytes("Custom Stream Format"))) == (payload, payload)


def test_max_bytes_validation(target, on_drop):
    def check(d):
        with pytest.raises(ValueError):
            d.get_bytes("HTML Format", max_bytes=-1)
        return d.get_bytes("HTML Format", max_bytes=0)

    assert on_drop(target, make_data_object({"HTML Format": HTML}), check) == b""


def test_file_contents_default_index(tmp_path, target, on_drop):
    archive = tmp_path / "a.zip"
    with zipfile.ZipFile(str(archive), "w") as zf:
        zf.writestr("x.txt", "data")
    try:
        data_object = shell_data_object(str(archive / "x.txt"))
    except OSError:
        pytest.skip("Explorer zip folder support is not available")
    assert on_drop(target, data_object, lambda d: (d.has("FileContents"), d.get_bytes("FileContents"))) == (True, b"data")


@pytest.mark.parametrize("raw", [
    utf16("こんにちは <b>世界</b>"),
    b"\xff\xfe" + utf16("こんにちは <b>世界</b>"),
    b"\xef\xbb\xbf" + "こんにちは <b>世界</b>".encode("utf-8"),
    "こんにちは <b>世界</b>".encode("utf-8") + b"\0",
], ids=["utf16-non-ascii-first", "utf16-bom", "utf8-bom", "utf8"])
def test_text_html_encodings(target, on_drop, raw):
    assert on_drop(target, make_data_object({"text/html": raw}), lambda d: d.html) == "こんにちは <b>世界</b>"


def test_empty_html_format_falls_back_to_text_html(target, on_drop):
    data_object = make_data_object({"HTML Format": b"\0", "text/html": utf16("<i>fallback</i>")})
    assert on_drop(target, data_object, lambda d: d.html) == "<i>fallback</i>"
    assert on_drop(target, make_data_object({"HTML Format": b"\0"}), lambda d: d.html) is None


def test_html_offsets_in_characters_use_markers():
    fragment = "<b>太字</b> テキスト"
    text = cf_html(fragment).decode("utf-8")
    end = text.index("<!--EndFragment-->")  # after the non-ASCII text: characters != bytes
    wrong = text.replace("EndFragment:%08d" % len(text[:end].encode()), "EndFragment:%08d" % end, 1)
    assert wrong != text
    assert parse_cf_html(wrong.encode("utf-8")) == fragment


def test_html_source_url_with_angle_bracket_and_spaces():
    raw = cf_html("<p>x</p>", source_url="https://a/?q=<b>").replace(b"SourceURL:", b"SourceURL: ")
    html = parse_cf_html(raw)
    assert html == "<p>x</p>" and html.source_url == "https://a/?q=<b>"


def test_word_fragment_is_stripped():
    assert parse_cf_html(cf_html("\r\n\r\n<p class=MsoNormal>Text</p>\r\n")) == "<p class=MsoNormal>Text</p>"


def test_url_edge_cases(target, on_drop):
    blank = make_data_object({"UniformResourceLocatorW": utf16("   ")})
    assert on_drop(target, blank, lambda d: d.url) is None
    moz = make_data_object({"text/x-moz-url": utf16("https://a.b/\r\nTitle" + LINE_SEPARATOR + "second part")})
    url = on_drop(target, moz, lambda d: d.url)
    assert url == "https://a.b/" and url.title == "Title" + LINE_SEPARATOR + "second part"


def test_format_id_validation():
    assert format_id("cf_unicodetext") == 13 == format_id("CF_UNICODETEXT")
    with pytest.raises(TypeError):
        format_id(True)
    with pytest.raises(ValueError):
        format_id(0x10000)


def test_drag_enter_base_exception_releases_data(target):
    data_object = make_data_object({"HTML Format": HTML})

    class Exiter(dpg_dnd.DragAndDrop):
        def DragEnter(self, data, keys):
            raise SystemExit

    exiter = Exiter()
    # comtypes logs the error with its traceback; a captured record would keep the
    # DragEnter frame (and its COM wrapper) alive, so silence the comtypes logger here.
    comtypes_logger = logging.getLogger("comtypes")
    old_level = comtypes_logger.level
    comtypes_logger.setLevel(logging.CRITICAL + 1)
    try:
        target.DragEnter(address(data_object), 0, 0, byref(wintypes.DWORD(ALL_EFFECTS)))
    except BaseException:
        pass
    finally:
        comtypes_logger.setLevel(old_level)
        exiter.unsubscribe()
    assert dpg_dnd.get_drop_data() is None
    gc.collect()
    assert data_object.AddRef() == 2
    data_object.Release()


def test_drop_reuses_drop_data_of_drag_enter(target):
    data_object = make_data_object({"HTML Format": HTML})
    seen = []

    class Probe(dpg_dnd.DragAndDrop):
        def DragEnter(self, data, keys):
            seen.append(dpg_dnd.get_drop_data())
            seen[-1].formats

        def Drop(self, data, keys):
            seen.append(dpg_dnd.get_drop_data())

    probe = Probe()
    try:
        effect = wintypes.DWORD(ALL_EFFECTS)
        target.DragEnter(address(data_object), 0, 0, byref(effect))
        target.Drop(address(data_object), 0, 0, byref(effect))
    finally:
        probe.unsubscribe()
    assert seen[0] is seen[1]
    assert dpg_dnd.get_drop_data() is None


# ---------- lifetime and HTML edge cases ----------
class DelayedTextDataObject(COMObject):
    """Offers CF_UNICODETEXT only once dropped, like sources with delayed rendering."""
    _com_interfaces_ = [IDataObject]

    def __init__(self, text):
        super().__init__()
        self.text, self.dropped, self.get_data_calls = text, False, 0

    def GetData(self, this, pformatetc, pmedium):
        self.get_data_calls += 1
        if not self.dropped or pformatetc[0].cfFormat != 13:
            return -2147221404  # DV_E_FORMATETC
        pmedium[0].tymed = TYMED_HGLOBAL
        pmedium[0].hGlobal = hglobal(utf16(self.text))
        pmedium[0].pUnkForRelease = None
        return 0


def drag_session(target, data_object, on_enter, on_drop, between=None):
    results = {}

    class Probe(dpg_dnd.DragAndDrop):
        def DragEnter(self, data, keys):
            results["enter"] = on_enter(dpg_dnd.get_drop_data(), data)

        def Drop(self, data, keys):
            results["drop"] = on_drop(dpg_dnd.get_drop_data(), data)

    probe = Probe()
    try:
        effect = wintypes.DWORD(ALL_EFFECTS)
        target.DragEnter(address(data_object), 0, 0, byref(effect))
        if between:
            between()
        target.Drop(address(data_object), 0, 0, byref(effect))
    finally:
        probe.unsubscribe()
    return results


def test_value_missing_in_drag_enter_is_read_again_in_drop(target):
    source = DelayedTextDataObject("late text")
    results = drag_session(target, source.QueryInterface(IDataObject),
                           on_enter=lambda d, data: (d, d.text, d.get_bytes(13)),
                           on_drop=lambda d, data: (d, data, d.text, d.get_bytes(13) is not None),
                           between=lambda: setattr(source, "dropped", True))
    enter_object, enter_text, enter_bytes = results["enter"]
    drop_object, data, text, has_bytes = results["drop"]
    assert (enter_text, enter_bytes) == (None, None)
    assert drop_object is enter_object
    assert (data, text, has_bytes) == ("late text", "late text", True)


def test_non_seekable_stream_after_partial_read(target, on_drop):
    payload = b"0123456789" * 5
    data_object = StreamDataObject("Custom Stream Format", stream=FakeStream(payload, seekable=False))

    def read(d):
        head = d.get_bytes("Custom Stream Format", max_bytes=10)
        with pytest.warns(dpg_dnd.DropDataWarning, match="cannot be rewound"):
            full = d.get_bytes("Custom Stream Format")
        return head, full

    assert on_drop(target, data_object.QueryInterface(IDataObject), read) == (payload[:10], None)


def test_big_data_and_file_contents_are_not_cached(target, on_drop):
    big = b"x" * (5 << 20)
    drop_data = on_drop(target, make_data_object({"Big Format": big, "Small Format": b"small"}),
                        lambda d: (d.get_bytes("Big Format"), d.get_bytes("Small Format"), d)[2])
    assert drop_data.get_bytes("Small Format") == b"small"
    with pytest.raises(RuntimeError):
        drop_data.get_bytes("Big Format")


def test_fatal_error_is_not_retried(target, on_drop):
    class Disconnected(COMObject):
        _com_interfaces_ = [IDataObject]
        calls = 0

        def GetData(self, this, pformatetc, pmedium):
            Disconnected.calls += 1
            return -2147417848  # RPC_E_DISCONNECTED

    def read(d):
        Disconnected.calls = 0  # Drop itself already asked for files and text
        return d.get_bytes("PNG"), Disconnected.calls

    assert on_drop(target, Disconnected().QueryInterface(IDataObject), read) == (None, 1)


def test_warning_points_to_user_code(target, on_drop):
    payload, data_object = stream_object(fail_after=6)
    with pytest.warns(dpg_dnd.DropDataWarning) as record:
        on_drop(target, data_object, lambda d: d.get_bytes("Custom Stream Format"))
    assert record[0].filename == __file__


def test_html_offsets_without_markers():
    fragment = "<b>日本語abc</b>"
    head = "Version:0.9\r\nStartHTML:{0:08d}\r\nEndHTML:{1:08d}\r\nStartFragment:{2:08d}\r\nEndFragment:{3:08d}\r\n"
    pre, post = "<html><body>", "</body></html>"
    size = len(head.format(0, 0, 0, 0))
    start, end = size + len(pre.encode()), size + len(pre.encode()) + len(fragment.encode())
    good = (head.format(size, end + len(post), start, end) + pre + fragment + post).encode()
    assert parse_cf_html(good) == fragment
    # offsets counted in characters: rejected even when they happen to fall on a character boundary
    bad_end = size + len(pre) + len(fragment)
    bad = (head.format(size, bad_end + len(post), start, bad_end) + pre + fragment + post).encode()
    assert parse_cf_html(bad) == pre + fragment + post


def test_html_body_line_looking_like_header():
    raw = b"Version:0.9\r\nStartHTML:-1\r\nEndHTML:-1\r\nNote: <b>x</b>\r\n<p>y</p>"
    assert parse_cf_html(raw) == "Note: <b>x</b>\r\n<p>y</p>"


def test_text_html_utf16_cjk_without_ascii(target, on_drop):
    assert on_drop(target, make_data_object({"text/html": "中文".encode("utf-16-le")}), lambda d: d.html) == "中文"


def test_format_id_names():
    with pytest.raises(ValueError):
        format_id("")
    with pytest.raises(ValueError):
        format_id("x" * 300)
    assert format_id("#13") == 13


def test_returned_lists_are_copies(tmp_path, target, on_drop):
    path = str(tmp_path / "a.txt")
    open(path, "w").close()

    def mutate(d):
        d.files.append("junk")
        d.formats.clear()
        return d.files, len(d.formats) > 0

    assert on_drop(target, shell_data_object(path), mutate) == ([path], True)


def test_new_drag_of_same_object_gets_new_drop_data(target):
    data_object = make_data_object({"HTML Format": HTML})
    seen = []

    class Probe(dpg_dnd.DragAndDrop):
        def DragEnter(self, data, keys):
            seen.append(dpg_dnd.get_drop_data())

    probe = Probe()
    try:
        effect = wintypes.DWORD(ALL_EFFECTS)
        target.DragEnter(address(data_object), 0, 0, byref(effect))
        target.DragLeave()
        target.DragEnter(address(data_object), 0, 0, byref(effect))
        target.DragLeave()
    finally:
        probe.unsubscribe()
    assert seen[0] is not seen[1]


def test_drop_with_other_object_replaces_stale_drop_data(target):
    first, second = make_data_object({"HTML Format": HTML}), make_data_object({"CF_UNICODETEXT": utf16("second")})
    effect = wintypes.DWORD(ALL_EFFECTS)
    target.DragEnter(address(first), 0, 0, byref(effect))  # no DragLeave: stale
    texts = []

    class Probe(dpg_dnd.DragAndDrop):
        def Drop(self, data, keys):
            texts.append(dpg_dnd.get_drop_data().text)

    probe = Probe()
    try:
        target.Drop(address(second), 0, 0, byref(effect))
    finally:
        probe.unsubscribe()
    assert texts == ["second"]
    assert first.AddRef() == 2  # the stale DropData released the first object
    first.Release()


# ---------- virtual files ----------
FD_ATTRIBUTES, FD_FILESIZE, DIRECTORY = 0x04, 0x40, 0x10


def descriptor(entries, wide=True):
    """entries: [(name, size or None, is_dir)] -> FileGroupDescriptor(W) bytes."""
    size_of, encoding = (592, "utf-16-le") if wide else (332, "mbcs")
    out = len(entries).to_bytes(4, "little")
    for name, size, is_dir in entries:
        record = bytearray(size_of)
        flags = FD_ATTRIBUTES | (FD_FILESIZE if size is not None else 0)
        record[0:4] = flags.to_bytes(4, "little")
        record[36:40] = (DIRECTORY if is_dir else 0).to_bytes(4, "little")
        if size is not None:
            record[64:68] = (size >> 32).to_bytes(4, "little")
            record[68:72] = (size & 0xFFFFFFFF).to_bytes(4, "little")
        encoded = name.encode(encoding)
        record[72:72 + len(encoded)] = encoded
        out += bytes(record)
    return out


class VirtualFilesDataObject(COMObject):
    """Like a zip folder or a browser: FileGroupDescriptorW + one FileContents per index."""
    _com_interfaces_ = [IDataObject]

    def __init__(self, contents, extra=None, wide=True, fail_index=None):
        super().__init__()
        self.contents = contents  # [(name, bytes or None for a folder)]
        entries = [(name, None if data is None else len(data), data is None) for name, data in contents]
        self.formats = {format_id("FileGroupDescriptorW" if wide else "FileGroupDescriptor"): descriptor(entries, wide)}
        for name, value in (extra or {}).items():
            self.formats[format_id(name)] = value
        self.fail_index = fail_index

    def QueryGetData(self, this, pformatetc):
        cf = pformatetc[0].cfFormat
        return 0 if cf in self.formats or cf == format_id("FileContents") else -2147221404

    def GetData(self, this, pformatetc, pmedium):
        cf, index = pformatetc[0].cfFormat, pformatetc[0].lindex
        if cf == format_id("FileContents"):
            if not 0 <= index < len(self.contents) or self.contents[index][1] is None:
                return -2147221400  # DV_E_LINDEX
            payload = self.contents[index][1]
            stream = FakeStream(payload, fail_after=len(payload) // 2 if index == self.fail_index else None)
            pointer = stream.QueryInterface(IStream)
            pointer.AddRef()
            pmedium[0].tymed, pmedium[0].hGlobal, pmedium[0].pUnkForRelease = TYMED_ISTREAM, ctypes.cast(pointer, c_void_p).value, None
            return 0
        if cf in self.formats:
            pmedium[0].tymed, pmedium[0].hGlobal, pmedium[0].pUnkForRelease = TYMED_HGLOBAL, hglobal(self.formats[cf]), None
            return 0
        return -2147221404


ZIP_LIKE = [("a.txt", b"first"), ("docs", None), ("docs\\b.txt", b"second"), ("日本語.txt", "unicode".encode())]


def test_virtual_files_list(target, on_drop):
    source = VirtualFilesDataObject(ZIP_LIKE).QueryInterface(IDataObject)
    files = on_drop(target, source, lambda d: [(f.index, f.name, f.size, f.is_dir, f.read()) for f in d.virtual_files])
    assert files == [(0, "a.txt", 5, False, b"first"), (1, "docs", None, True, None),
                     (2, "docs\\b.txt", 6, False, b"second"), (3, "日本語.txt", 7, False, b"unicode")]


def test_virtual_files_save_all(tmp_path, target, on_drop):
    source = VirtualFilesDataObject(ZIP_LIKE).QueryInterface(IDataObject)
    saved = on_drop(target, source, lambda d: d.save_all(str(tmp_path)))
    assert (tmp_path / "a.txt").read_bytes() == b"first"
    assert (tmp_path / "docs" / "b.txt").read_bytes() == b"second"
    assert (tmp_path / "日本語.txt").read_bytes() == b"unicode"
    assert len(saved) == 4


def test_virtual_file_names_cannot_escape_the_folder(tmp_path, target, on_drop):
    source = VirtualFilesDataObject([("..\\..\\evil.txt", b"x"), ("C:\\Windows\\bad?.txt", b"y"), ("CON", b"z")])
    folder = tmp_path / "inbox"
    saved = on_drop(target, source.QueryInterface(IDataObject), lambda d: d.save_all(str(folder)))
    assert all(os.path.abspath(path).startswith(str(folder)) for path in saved)
    assert sorted(p.name for p in folder.rglob("*") if p.is_file()) == ["_CON", "bad_.txt", "evil.txt"]


def test_virtual_file_large_is_streamed_to_disk(tmp_path, target, on_drop):
    big = bytes(range(256)) * (6 << 12)  # 6 MiB, above the cache limit
    source = VirtualFilesDataObject([("big.bin", big)]).QueryInterface(IDataObject)
    path = on_drop(target, source, lambda d: d.virtual_files[0].save(str(tmp_path)))
    assert open(path, "rb").read() == big


def test_virtual_file_failed_save_leaves_no_file(tmp_path, target, on_drop):
    source = VirtualFilesDataObject([("broken.bin", b"x" * 100)], fail_index=0).QueryInterface(IDataObject)
    with pytest.warns(dpg_dnd.DropDataWarning):
        path = on_drop(target, source, lambda d: d.virtual_files[0].save(str(tmp_path)))
    assert path is None and not (tmp_path / "broken.bin").exists()


def test_virtual_files_ansi_descriptor(target, on_drop):
    source = VirtualFilesDataObject([("old.txt", b"ansi")], wide=False).QueryInterface(IDataObject)
    assert on_drop(target, source, lambda d: [(f.name, f.read()) for f in d.virtual_files]) == [("old.txt", b"ansi")]


def test_virtual_files_empty_for_real_files_and_links(tmp_path, target, on_drop):
    path = str(tmp_path / "real.txt")
    open(path, "w").close()
    assert on_drop(target, shell_data_object(path), lambda d: d.virtual_files) == []  # Explorer offers both
    chrome_link = VirtualFilesDataObject([("Example.url", b"[InternetShortcut]")],
                                         extra={"UniformResourceLocatorW": utf16("https://example.com/"),
                                                "chromium/x-ignore-file-contents": b"1"})
    assert on_drop(target, chrome_link.QueryInterface(IDataObject), lambda d: d.virtual_files) == []
    firefox_link = VirtualFilesDataObject([("Example.url", b"[InternetShortcut]")],
                                          extra={"UniformResourceLocatorW": utf16("https://example.com/")})
    assert on_drop(target, firefox_link.QueryInterface(IDataObject), lambda d: d.virtual_files) == []
    image = VirtualFilesDataObject([("photo.jpg", b"\xff\xd8\xff")],
                                   extra={"UniformResourceLocatorW": utf16("https://example.com/page")})
    assert [f.name for f in on_drop(target, image.QueryInterface(IDataObject), lambda d: d.virtual_files)] == ["photo.jpg"]


def test_virtual_files_metadata_survives_the_callback(target, on_drop):
    source = VirtualFilesDataObject([("a.txt", b"first")]).QueryInterface(IDataObject)
    files = on_drop(target, source, lambda d: d.virtual_files)
    assert files[0].name == "a.txt" and files[0].size == 5
    with pytest.raises(RuntimeError):
        files[0].read()


def test_virtual_file_from_real_zip(tmp_path, target, on_drop):
    archive = tmp_path / "a.zip"
    with zipfile.ZipFile(str(archive), "w") as zf:
        zf.writestr("inner.txt", "zip content")
    try:
        data_object = shell_data_object(str(archive / "inner.txt"))
    except OSError:
        pytest.skip("Explorer zip folder support is not available")
    files = on_drop(target, data_object, lambda d: [(f.name, f.size, f.read()) for f in d.virtual_files])
    assert files == [("inner.txt", 11, b"zip content")]
