from __future__ import annotations

import itertools
import traceback
from enum import IntEnum
from pathlib import Path
from typing import Type, TypeVar, Dict, Callable, Any, Union, List

DragAndDropDataObject = Union[None, str, List[str]]
SubscriptionTag = TypeVar('SubscriptionTag', bound=int)


class KEYSTATE(IntEnum):
    """Keys and mouse buttons held during the drag (`grfKeyState` of IDropTarget methods).

    https://learn.microsoft.com/en-us/windows/win32/api/oleidl/nf-oleidl-idroptarget-dragenter
    MK_LBUTTON..MK_MBUTTON: https://learn.microsoft.com/en-us/windows/win32/inputdev/wm-lbuttondown
    MK_ALT = 0x20 is from oleidl.h; in OLE drag-and-drop this bit is ALT, not MK_XBUTTON1.
    """
    LEFT = 1  # MK_LBUTTON  0x01
    RIGHT = 2  # MK_RBUTTON  0x02
    SHIFT = 4  # MK_SHIFT    0x04
    CTRL = 8  # MK_CONTROL  0x08
    MIDDLE = 16  # MK_MBUTTON  0x10
    ALT = 32  # MK_ALT      0x20


class DROPEFFECT(IntEnum):
    """What the drop will do; shown as the cursor icon.

    https://learn.microsoft.com/en-us/windows/win32/com/dropeffect-constants
    The drag source acts on the result after the drop, see DoDragDrop:
    https://learn.microsoft.com/en-us/windows/win32/api/ole2/nf-ole2-dodragdrop
    """
    NONE = 0  # DROPEFFECT_NONE: "Drop target cannot accept the data." (no-drop cursor)
    COPY = 1  # DROPEFFECT_COPY: "The original data is untouched by the drag source."
    MOVE = 2  # DROPEFFECT_MOVE: "Drag source should remove the data." WordPad/Word then
    #           delete the dragged text; Explorer does not delete files.
    LINK = 4  # DROPEFFECT_LINK: "Drag source should create a link to the original data."


# COPY, not MOVE as Microsoft's no-keys convention suggests: MOVE makes the source
# (e.g. WordPad) delete the dragged text, and this library only reads the data.
_now_drop_effect: DROPEFFECT = DROPEFFECT.COPY


def set_drop_effect(effect: DROPEFFECT = DROPEFFECT.NONE):
    """Set the effect returned to Windows from DragEnter/DragOver/Drop.

    If the source does not allow it, COPY is used when allowed, otherwise NONE.
    """
    global _now_drop_effect
    _now_drop_effect = effect


def get_drop_effect() -> DROPEFFECT:
    return _now_drop_effect


class DragAndDrop():
    __subscribers: Dict[SubscriptionTag, Type[DragAndDrop]] = {}
    __subscription_tag: SubscriptionTag = None
    __tag_counter = itertools.count(1)

    def DragEnter(self, dataObject: DragAndDropDataObject, keyState: list[KEYSTATE]):
        ...

    def DragOver(self, keyState: list[KEYSTATE]):
        ...

    def DragLeave(self):
        ...

    def Drop(self, dataObject: DragAndDropDataObject, keyState: list[KEYSTATE]):
        ...

    def __init__(self):
        if self.__subscription_tag:
            self._unsubscribe(self.__subscription_tag)
        self.__subscription_tag = self._subscribe(self)  # noqa

    def __del__(self):
        self.unsubscribe()

    @property
    def is_subscribed(self) -> bool:
        """True if this object currently receives drag-and-drop events."""
        return self.__subscription_tag in self.__subscribers

    def subscribe(self):
        """Start receiving drag-and-drop events again after unsubscribe().

        Called automatically in __init__. Re-subscribed objects are called last.
        """
        if not self.is_subscribed:
            self.__subscription_tag = self._subscribe(self)

    def unsubscribe(self):
        """Stop receiving drag-and-drop events.

        `del obj` does not do this: the subscriber list keeps a reference to the object.
        """
        if self.__subscription_tag:
            self._unsubscribe(self.__subscription_tag)
            self.__subscription_tag = None

    @classmethod
    def _subscribe(cls, self: Type[DragAndDrop]) -> SubscriptionTag:
        subscription_tag = next(cls.__tag_counter)
        cls.__subscribers[subscription_tag] = self
        return subscription_tag

    @classmethod
    def _unsubscribe(self, subscription_tag: SubscriptionTag):
        if subscription_tag in self.__subscribers:
            del self.__subscribers[subscription_tag]

    @classmethod
    def _DragEnter(cls, dataObject, keyState):
        for self in list(cls.__subscribers.values()):
            try:
                self.DragEnter(dataObject, keyState)  # noqa
            except Exception:
                traceback.print_exc()

    @classmethod
    def _DragOver(cls, keyState):
        for self in list(cls.__subscribers.values()):
            try:
                self.DragOver(keyState)  # noqa
            except Exception:
                traceback.print_exc()

    @classmethod
    def _DragLeave(cls):
        for self in list(cls.__subscribers.values()):
            try:
                self.DragLeave()  # noqa
            except Exception:
                traceback.print_exc()

    @classmethod
    def _Drop(cls, dataObject, keyState):
        for self in list(cls.__subscribers.values()):
            try:
                self.Drop(dataObject, keyState)  # noqa
            except Exception:
                traceback.print_exc()


class _DragAndDropForFunctions(DragAndDrop):
    def DragEnter(self, dataObject, keyState):
        ...

    def DragOver(self, keyState):
        ...

    def DragLeave(self):
        ...

    def Drop(self, dataObject, keyState):
        ...


# Created at import, so set_*() works before initialize(). Functions assigned to
# the instance are not bound as methods and receive exactly (data, keys).
_functions_handler = _DragAndDropForFunctions()


def set_drag_enter(function: Callable[[DragAndDropDataObject, list[KEYSTATE]], Any] = None):
    if function is None:
        function = lambda *args, **kwargs: ...
    _functions_handler.DragEnter = function


def set_drag_over(function: Callable[[list[KEYSTATE]], Any] = None):
    if function is None:
        function = lambda *args, **kwargs: ...
    _functions_handler.DragOver = function


def set_drag_leave(function: Callable[[], Any] = None):
    if function is None:
        function = lambda *args, **kwargs: ...
    _functions_handler.DragLeave = function


def set_drop(function: Callable[[DragAndDropDataObject, list[KEYSTATE]], Any] = None):
    if function is None:
        function = lambda *args, **kwargs: ...
    _functions_handler.Drop = function
