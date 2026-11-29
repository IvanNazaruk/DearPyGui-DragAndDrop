import ctypes
import os
from ctypes import POINTER, byref, c_void_p, wintypes

import dearpygui.dearpygui as dpg
import pytest
from comtypes import COMObject, GUID, HRESULT, IUnknown, STDMETHOD

import DearPyGui_DragAndDrop as dpg_dnd
from DearPyGui_DragAndDrop import _ole
from DearPyGui_DragAndDrop._ole import (CF_UNICODETEXT, DV_E_FORMATETC, S_OK, TYMED_HGLOBAL,
                                        DropTarget, IDataObject, IDropTarget, key_state_to_keys_list)

_ole.ole32.OleInitialize(None)


# ---------- helpers: real IDataObject objects ----------
class IShellItem(IUnknown):
    _iid_ = GUID("{43826D1E-E718-42EE-BC55-A1E261C37BFE}")
    _methods_ = [STDMETHOD(HRESULT, "BindToHandler", [c_void_p, POINTER(GUID), POINTER(GUID), POINTER(c_void_p)])]


BHID_DataObject = GUID("{B8C0BD9F-ED24-455C-83E6-D5390C4FE8C4}")
shell32 = ctypes.WinDLL("shell32")
shell32.SHCreateItemFromParsingName.argtypes = [wintypes.LPCWSTR, c_void_p, POINTER(GUID), POINTER(c_void_p)]
shell32.SHCreateItemFromParsingName.restype = HRESULT
kernel32 = ctypes.WinDLL("kernel32")
kernel32.GlobalAlloc.argtypes = [wintypes.UINT, ctypes.c_size_t]
kernel32.GlobalAlloc.restype = c_void_p


def shell_data_object(path):
    """IDataObject that Explorer would produce when dragging `path`."""
    item = c_void_p()
    shell32.SHCreateItemFromParsingName(path, None, byref(IShellItem._iid_), byref(item))
    item = ctypes.cast(item, POINTER(IShellItem))
    data = c_void_p()
    item.BindToHandler(None, byref(BHID_DataObject), byref(IDataObject._iid_), byref(data))
    return ctypes.cast(data, POINTER(IDataObject))


class TextDataObject(COMObject):
    _com_interfaces_ = [IDataObject]

    def __init__(self, text):
        super().__init__()
        self.text = text

    def GetData(self, this, pformatetc, pmedium):
        if pformatetc[0].cfFormat != CF_UNICODETEXT:
            return DV_E_FORMATETC
        raw = ctypes.create_unicode_buffer(self.text)
        handle = kernel32.GlobalAlloc(0x0002, ctypes.sizeof(raw))  # GMEM_MOVEABLE
        pointer = _ole.kernel32.GlobalLock(handle)
        ctypes.memmove(pointer, raw, ctypes.sizeof(raw))
        _ole.kernel32.GlobalUnlock(handle)
        pmedium[0].tymed = TYMED_HGLOBAL
        pmedium[0].hGlobal = handle
        pmedium[0].pUnkForRelease = None
        return S_OK


ALL_EFFECTS = 1 | 2 | 4  # source allows COPY | MOVE | LINK


def address(com_pointer):
    return ctypes.cast(com_pointer, c_void_p).value


# ---------- fixtures ----------
@pytest.fixture(scope="module", autouse=True)
def dpg_context():
    dpg.create_context()
    yield
    dpg.destroy_context()


@pytest.fixture(autouse=True)
def reset_effect():
    yield
    dpg_dnd.set_drop_effect(dpg_dnd.DROPEFFECT.COPY)


@pytest.fixture
def recorder():
    class Recorder(dpg_dnd.DragAndDrop):
        def __init__(self):
            super().__init__()
            self.events = []

        def DragEnter(self, data, keys):
            self.events.append(("enter", data, keys))

        def DragOver(self, keys):
            self.events.append(("over", keys))

        def DragLeave(self):
            self.events.append(("leave",))

        def Drop(self, data, keys):
            self.events.append(("drop", data, keys))

    rec = Recorder()
    yield rec
    rec.unsubscribe()


@pytest.fixture
def target():
    return DropTarget().QueryInterface(IDropTarget)


# ---------- tests ----------
def test_key_state():
    K = dpg_dnd.KEYSTATE
    assert key_state_to_keys_list(0) == []
    assert key_state_to_keys_list(1 | 4 | 8) == [K.SHIFT, K.CTRL]
    assert key_state_to_keys_list(63) == [K.SHIFT, K.CTRL, K.ALT]
    assert key_state_to_keys_list(1 | 2 | 16) == []  # mouse buttons are never reported


def test_drop_files(tmp_path, recorder, target):
    path = str(tmp_path / "file with spaces.txt")
    open(path, "w").close()
    data = shell_data_object(path)
    effect = wintypes.DWORD(ALL_EFFECTS)

    dpg_dnd.set_drop_effect(dpg_dnd.DROPEFFECT.COPY)
    target.DragEnter(address(data), 1, 0, byref(effect))
    assert effect.value == dpg_dnd.DROPEFFECT.COPY
    target.DragOver(1 | 8, 0, byref(effect))
    target.Drop(address(data), 0, 0, byref(effect))

    assert recorder.events == [
        ("enter", [path], []),
        ("over", [dpg_dnd.KEYSTATE.CTRL]),
        ("drop", [path], []),
    ]


def test_drop_text_and_leave(recorder, target):
    data = TextDataObject("Hello, DearPyGui!").QueryInterface(IDataObject)
    effect = wintypes.DWORD(ALL_EFFECTS)
    dpg_dnd.set_drop_effect(dpg_dnd.DROPEFFECT.MOVE)
    target.DragEnter(address(data), 0, 0, byref(effect))
    target.DragLeave()
    effect.value = ALL_EFFECTS
    target.Drop(address(data), 0, 0, byref(effect))
    assert effect.value == dpg_dnd.DROPEFFECT.MOVE
    assert recorder.events == [
        ("enter", "Hello, DearPyGui!", []),
        ("leave",),
        ("drop", "Hello, DearPyGui!", []),
    ]


UNICODE_SAMPLES = {
    # Latin with diacritics
    "english": "Hello world",
    "german": "Grüße, Straße",
    "french": "Ça va, garçon élève",
    "spanish": "¡Hola, señor! ¿Qué tal",  # no "?": not allowed in Windows file names
    "portuguese": "Olá, coração ação",
    "polish": "Zażółć gęślą jaźń",
    "czech": "Příliš žluťoučký kůň",
    "turkish": "İstanbul ığdır şeker",
    "icelandic": "Þórður ærður",
    "vietnamese": "Tiếng Việt có dấu",
    "romanian": "Țară și știință",
    # Cyrillic
    "russian": "Привет мир",
    "ukrainian": "Привіт, ґанок",
    "serbian": "Здраво свете",
    "kazakh": "Сәлем әлем",
    # Other European scripts
    "greek": "Γειά σου κόσμε",
    "armenian": "Բարեւ աշխարհ",
    "georgian": "გამარჯობა მსოფლიო",
    # Right-to-left
    "arabic": "مرحبا بالعالم",
    "persian": "سلام دنیا",
    "urdu": "ہیلو دنیا",
    "hebrew": "שלום עולם",
    "yiddish": "שלום וועלט",
    "mixed_rtl_ltr": "abc שלום 123 مرحبا",
    # South Asia
    "hindi": "नमस्ते दुनिया",
    "bengali": "ওহে বিশ্ব",
    "punjabi": "ਸਤਿ ਸ੍ਰੀ ਅਕਾਲ",
    "gujarati": "નમસ્તે વિશ્વ",
    "tamil": "வணக்கம் உலகம்",
    "telugu": "హలో ప్రపంచం",
    "kannada": "ಹಲೋ ವಿಶ್ವ",
    "malayalam": "ഹലോ ലോകം",
    "sinhala": "ආයුබෝවන් ලෝකය",
    "nepali": "नमस्कार संसार",
    "tibetan": "བཀྲ་ཤིས་བདེ་ལེགས",
    # Southeast Asia
    "thai": "สวัสดีชาวโลก",
    "lao": "ສະບາຍດີໂລກ",
    "khmer": "សួស្តី​ពិភពលោក",
    "burmese": "မင်္ဂလာပါ ကမ္ဘာ",
    # East Asia
    "chinese_simplified": "你好世界",
    "chinese_traditional": "你好世界 繁體字",
    "japanese": "こんにちは世界 カタカナ 漢字",
    "korean": "안녕하세요 세계",
    "mongolian": "ᠮᠣᠩᠭᠣᠯ ᠪᠢᠴᠢᠭ",
    # Africa and Americas
    "amharic": "ሰላም ልዑል",
    "tifinagh": "ⴰⵣⵓⵍ ⴰⵎⴰⴹⴰⵍ",
    "cherokee": "ᎣᏏᏲ ᎡᎶᎯ",
    "inuktitut": "ᐊᐃᓐᖓᐃ ᓄᓇ",
    # Special cases
    "emoji": "drop 🎉👍",  # outside the BMP: UTF-16 surrogate pairs
    "emoji_zwj": "👨‍👩‍👧‍👦 🏳️‍🌈",  # sequences joined with ZERO WIDTH JOINER
    "math_letters": "𝕳𝖊𝖑𝖑𝖔 𝒲𝑜𝓇𝓁𝒹",  # outside the BMP
    "combining": "éñ",  # e + U+0301, n + U+0303 (not normalized by NTFS)
    "mixed": "Ünïcödé café ñ",
}


@pytest.mark.parametrize("text", UNICODE_SAMPLES.values(), ids=UNICODE_SAMPLES.keys())
def test_unicode_text(recorder, target, text):
    data = TextDataObject(text).QueryInterface(IDataObject)
    target.Drop(address(data), 0, 0, byref(wintypes.DWORD(ALL_EFFECTS)))
    assert recorder.events == [("drop", text, [])]


@pytest.mark.parametrize("name", UNICODE_SAMPLES.values(), ids=UNICODE_SAMPLES.keys())
def test_unicode_file_names(tmp_path, recorder, target, name):
    folder = tmp_path / name
    folder.mkdir()
    path = str(folder / (name + ".txt"))
    open(path, "w").close()
    data = shell_data_object(path)  # keep the object alive during the call
    target.Drop(address(data), 0, 0, byref(wintypes.DWORD(ALL_EFFECTS)))
    assert recorder.events == [("drop", [path], [])]


def test_unknown_format_gives_none(recorder, target):
    class Empty(COMObject):
        _com_interfaces_ = [IDataObject]

    data = Empty().QueryInterface(IDataObject)  # every method returns E_NOTIMPL
    target.Drop(address(data), 0, 0, byref(wintypes.DWORD(0)))
    assert recorder.events == [("drop", None, [])]


def test_repeated_drops_do_not_leak_or_crash(tmp_path, recorder, target):
    path = str(tmp_path / "a.txt")
    open(path, "w").close()
    data = shell_data_object(path)
    for _ in range(500):
        target.Drop(address(data), 0, 0, byref(wintypes.DWORD(0)))
    assert len(recorder.events) == 500
    # AddRef/Release balanced: refcount 1, +1 for this call
    assert data.AddRef() == 2
    data.Release()


def test_default_effect_is_copy(target):
    assert dpg_dnd.get_drop_effect() == dpg_dnd.DROPEFFECT.COPY
    effect = wintypes.DWORD(ALL_EFFECTS)
    target.DragOver(0, 0, byref(effect))
    assert effect.value == dpg_dnd.DROPEFFECT.COPY


@pytest.mark.parametrize("wanted, allowed, expected", [
    ("MOVE", 1 | 2, "MOVE"),
    ("MOVE", 1, "COPY"),  # fallback to COPY
    ("COPY", 2, "NONE"),  # never force a move
    ("LINK", 1 | 4, "LINK"),
    ("NONE", 1 | 2 | 4, "NONE"),
    ("COPY", 0, "NONE"),
])
def test_effect_respects_allowed_effects(target, wanted, allowed, expected):
    E = dpg_dnd.DROPEFFECT
    dpg_dnd.set_drop_effect(E[wanted])
    for call in (lambda e: target.DragOver(0, 0, byref(e)),
                 lambda e: target.DragEnter(None, 0, 0, byref(e)),
                 lambda e: target.Drop(None, 0, 0, byref(e))):
        effect = wintypes.DWORD(allowed)
        call(effect)
        assert effect.value == E[expected]


def test_set_functions_work_before_initialize():
    calls = []
    dpg_dnd.set_drop(lambda data, keys: calls.append(("drop", data, keys)))
    dpg_dnd.set_drag_enter(lambda data, keys: calls.append(("enter", data, keys)))
    dpg_dnd.set_drag_over(lambda keys: calls.append(("over", keys)))
    dpg_dnd.set_drag_leave(lambda: calls.append(("leave",)))
    try:
        dpg_dnd.DragAndDrop._DragEnter("x", [])
        dpg_dnd.DragAndDrop._DragOver([])
        dpg_dnd.DragAndDrop._DragLeave()
        dpg_dnd.DragAndDrop._Drop("x", [])
    finally:
        for reset in (dpg_dnd.set_drop, dpg_dnd.set_drag_enter, dpg_dnd.set_drag_over, dpg_dnd.set_drag_leave):
            reset()
    assert calls == [("enter", "x", []), ("over", []), ("leave",), ("drop", "x", [])]


def test_subscriber_created_inside_callback(recorder):
    created = []

    class Spawner(dpg_dnd.DragAndDrop):
        def Drop(self, data, keys):
            created.append(dpg_dnd.DragAndDrop())

    spawner = Spawner()
    try:
        dpg_dnd.DragAndDrop._Drop("x", [])
    finally:
        spawner.unsubscribe()
        for obj in created:
            obj.unsubscribe()
    assert recorder.events == [("drop", "x", [])]
    assert len(created) == 1


def test_unsubscribe_and_subscribe(recorder):
    assert recorder.is_subscribed
    recorder.unsubscribe()
    assert not recorder.is_subscribed
    recorder.unsubscribe()  # second call is a no-op
    dpg_dnd.DragAndDrop._Drop("ignored", [])
    assert recorder.events == []

    recorder.subscribe()
    recorder.subscribe()  # no duplicate subscription
    assert recorder.is_subscribed
    dpg_dnd.DragAndDrop._Drop("x", [])
    assert recorder.events == [("drop", "x", [])]


def test_del_keeps_subscription_unsubscribe_removes_it():
    calls = []

    class Handler(dpg_dnd.DragAndDrop):
        def Drop(self, data, keys):
            calls.append(data)

    handler = Handler()
    ref = handler
    del handler  # the subscriber list still references the object
    dpg_dnd.DragAndDrop._Drop("a", [])
    ref.unsubscribe()
    dpg_dnd.DragAndDrop._Drop("b", [])
    assert calls == ["a"]


def test_initialize_registers_on_real_window():
    """initialize() finds the viewport and registers it as a drop target."""
    from DearPyGui_DragAndDrop import _setup
    dpg.create_viewport(title="dnd-test-%d" % os.getpid(), width=200, height=200)
    dpg.setup_dearpygui()
    dpg.show_viewport()
    dpg_dnd.initialize()
    import time
    deadline = time.time() + 10
    while _setup._drop_target is None and time.time() < deadline:
        dpg.render_dearpygui_frame()
    for _ in range(5):
        dpg.render_dearpygui_frame()
    assert _setup._drop_target is not None
    # a second registration on the same window must fail with DRAGDROP_E_ALREADYREGISTERED
    with pytest.raises(OSError) as err:
        _ole.ole32.RegisterDragDrop(_setup.hwnd, _setup._drop_target.QueryInterface(IDropTarget))
    assert (err.value.winerror & 0xFFFFFFFF) == 0x80040101
