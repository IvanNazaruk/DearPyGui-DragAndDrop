import ctypes
import threading
import zipfile
from ctypes import POINTER, byref, c_void_p, wintypes

import dearpygui.dearpygui as dpg
import pytest
from comtypes import GUID, HRESULT

import DearPyGui_DragAndDrop as dpg_dnd
from DearPyGui_DragAndDrop._ole import (DVASPECT_CONTENT, FORMATETC, STGMEDIUM, TYMED_HGLOBAL, TYMED_ISTREAM,
                                        DropTarget, IDataObject, IDropTarget, format_id)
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
