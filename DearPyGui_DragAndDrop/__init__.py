import threading

from . import main as __main
from . import _setup as __setup
from .main import DROPEFFECT, KEYSTATE
from .main import DragAndDrop, DragAndDropDataObject
from .main import set_drag_enter, set_drag_over, set_drag_leave, set_drop
from .main import set_drop_effect, get_drop_effect
from ._data import DropData, DropDataWarning, DropHTML, DropURL, FormatInfo, VirtualFile, get_drop_data

try:
    from ._version import __version__
except ImportError:  # running from a source checkout without a build
    __version__ = "0.0.0+unknown"


def initialize():
    threading.Thread(target=__setup.setup, daemon=True).start()
