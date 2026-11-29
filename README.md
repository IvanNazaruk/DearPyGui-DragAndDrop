# DearPyGui-DragAndDrop

Drag files, text, links and other data from any Windows application (Explorer, a browser, Word,
Telegram, ...) and drop them into your [DearPyGui](https://github.com/hoffstadt/DearPyGui) window.
Windows only.

DearPyGui's own `add_drag_payload` / `drop_callback` handle dragging items *inside* your window;
this library is for things dragged in *from other applications*.

![demo](https://user-images.githubusercontent.com/46572469/210178591-3011e753-82ed-4d8f-8652-87375d7366e0.gif)

## Install

```shell
pip install DearPyGui-DragAndDrop
```

Requires Python 3.7+, `dearpygui` and `comtypes` (installed automatically).

## Quick start

```python
import dearpygui.dearpygui as dpg

import DearPyGui_DragAndDrop as dpg_dnd

dpg.create_context()
dpg_dnd.initialize()  # after create_context() and before start_dearpygui()
dpg.create_viewport(title="Drag and drop example", width=600, height=600)


def drop(data, keys):
    print(data)  # e.g. ['C:\\Users\\me\\photo.jpg'] or 'some text'
    print(keys)  # keys held while dropping, e.g. [KEYSTATE.CTRL]


dpg_dnd.set_drop(drop)

dpg.setup_dearpygui()
dpg.show_viewport()
dpg.start_dearpygui()
dpg.destroy_context()
```

Run it, drag a file from Explorer onto the window and release the mouse button:
`drop` is called with the file path.

## How a drag works

While the user drags something over your app's window, Windows reports four events.
You can react to each of them; all are optional.

| Event | When | Set with | Your function receives |
|---|---|---|---|
| drag enter | the cursor enters your app's window | `set_drag_enter(func)` | `data`, `keys` |
| drag over | the cursor moves over your app's window (many times per second) | `set_drag_over(func)` | `keys` |
| drag leave | the cursor leaves your app's window, the user presses Esc, or releases the button while the effect is `NONE` | `set_drag_leave(func)` | nothing |
| drop | the mouse button is released over your app's window and the effect is not `NONE` | `set_drop(func)` | `data`, `keys` |

A typical use: show a "Drop here" hint in `drag_enter`, hide it in `drag_leave` and `drop`,
handle the data in `drop`. Calling `set_drop()` without a function removes it again.

### `data`: what was dragged

| Dragged | `data` |
|---|---|
| one or more files or folders | list of paths: `['C:\\a.txt', 'C:\\b.png']` |
| text, a link | `str` |
| an image from a browser | depends on the browser: Firefox gives a list with a temporary file, Chrome/Edge give the link of the page the image was on (`str`), not the image itself; see [Images](#images) |
| anything else (an image from Telegram or Word, a file inside a zip, ...) | `None`, see [More data](#more-data-links-html-images-and-other-formats) |

### `keys`: modifier keys held

A list of the modifier keys held: `dpg_dnd.KEYSTATE.SHIFT`, `CTRL`, `ALT`.

```python
def drop(data, keys):
    if dpg_dnd.KEYSTATE.CTRL in keys:
        print("dropped with Ctrl held")
```

### The cursor: drop effect

The cursor shows the user what the drop will do. Set it with `set_drop_effect(effect)`, usually
in `drag_over`:

| Effect | Cursor | Meaning for the application you drag from |
|---|---|---|
| `DROPEFFECT.COPY` (default) | arrow with `+` | keeps its data |
| `DROPEFFECT.MOVE` | arrow | may **delete** its data after the drop (e.g. WordPad deletes the dragged text) |
| `DROPEFFECT.LINK` | arrow with a shortcut sign | creates a link |
| `DROPEFFECT.NONE` | "not allowed" sign | the drop is refused |

For example, accept drops only on one DearPyGui window (a `child_window` works the same):

```python
with dpg.window(label="Drop zone", width=300, height=200) as drop_zone:
    dpg.add_text("Drop files here")


def drag_enter(data, keys):
    dpg_dnd.set_drop_effect(dpg_dnd.DROPEFFECT.NONE)  # start every drag with "not allowed"


def drag_over(keys):
    if dpg.is_item_hovered(drop_zone):
        dpg_dnd.set_drop_effect(dpg_dnd.DROPEFFECT.COPY)
    else:
        dpg_dnd.set_drop_effect(dpg_dnd.DROPEFFECT.NONE)  # "not allowed" cursor outside drop_zone


def drop(data, keys):  # only called over drop_zone: elsewhere the effect is NONE
    print("dropped on the zone:", data)


dpg_dnd.set_drag_enter(drag_enter)
dpg_dnd.set_drag_over(drag_over)
dpg_dnd.set_drop(drop)
```

- Keep the default `COPY` unless you really move data: with `MOVE` the other application may
  remove what was dragged.
- `set_drop_effect()` without an argument sets `NONE` (refuse), not the default.
- The effect stays until you change it, also for the next drag: reset it in `drag_enter` as above.
- If the application you drag from does not allow the chosen effect, `COPY` is used when
  allowed, otherwise the drop is refused.

### Several handlers: the `DragAndDrop` class

`set_drop()` and the other `set_*` functions hold one function each. For several independent
handlers (e.g. several drop zones) subclass `DragAndDrop` and override any of
`DragEnter(self, data, keys)`, `DragOver(self, keys)`, `DragLeave(self)` and `Drop(self, data, keys)`.
Every created object receives every event, so each drop zone checks itself whether it is
hovered (see [Example №5](Examples/example5.py)):

```python
class FileList(dpg_dnd.DragAndDrop):
    def DragOver(self, keys): ...
    def Drop(self, data, keys):
        print("FileList got", data)


file_list = FileList()  # starts receiving events
file_list.unsubscribe()  # stops; file_list.subscribe() starts again
print(file_list.is_subscribed)
```

If you define `__init__`, call `super().__init__()`, otherwise the object receives nothing.
`del file_list` does not stop the events, call `unsubscribe()`.
Functions set with `set_*` are called first, then the objects in the order they were created;
the last `set_drop_effect()` call wins. So a `set_drag_over` function can refuse by default
(`NONE`) and the hovered zone allow the drop (`COPY`), as Example №5 does. Don't set `NONE`
in a zone's `DragOver` when it is not hovered: the zones called after it would overwrite the
`COPY` of the hovered one, or it would overwrite theirs.

## More data: links, HTML, images and other formats

An application usually offers what you drag in several **formats** at once. For example, a link
from a browser comes as plain text, as a URL and often also as HTML; an image from Firefox comes as a PNG,
as a bitmap and as a file. `data` only shows the simplest one (files or text).
`dpg_dnd.get_drop_data()` gives access to all of them:

```python
def drop(data, keys):
    d = dpg_dnd.get_drop_data()

    if d.url:  # a link from a browser; images from a browser have a url too, so check d.virtual_files before d.url
        print(d.url, d.url.title)  # 'https://example.com/', 'Example Domain'
    elif d.html:  # a selection from a browser, Word or Excel
        print(d.html)  # '<b>bold</b> text'
        print(d.html.source_url)  # the page it came from
```

### Images

Every application hands over images differently:

| Dragged from | Where the image is |
|---|---|
| Firefox | `data` is a list with a temporary image file (copy it if you want to keep it) |
| Chrome, Edge | a virtual file with the original image, see [Virtual files](#virtual-files) |
| Telegram | the `image/png` format (no file name) |
| Word | the `PNG` format (no file name) |

```python
def drop(data, keys):
    if isinstance(data, list):  # Firefox: already a file on disk
        print("image file:", data[0])
        return
    d = dpg_dnd.get_drop_data()
    if d.virtual_files:  # Chrome / Edge: the original file with its name, e.g. "photo.jpg"
        print("saved:", d.virtual_files[0].save("downloads"))
        return
    content = d.get_bytes("image/png") or d.get_bytes("PNG")  # Telegram / Word
    if content:
        with open("dropped.png", "wb") as file:
            file.write(content)
        # dpg.load_image("dropped.png") loads it for a DearPyGui texture
```

### Virtual files

Some drags contain files that do not exist on disk: files dragged from inside a zip in
Explorer, an image dragged from Chrome or Edge, an e-mail attachment. For them `data` is
`None` (or a URL) and `d.virtual_files` lists them:

```python
def drop(data, keys):
    d = dpg_dnd.get_drop_data()
    for file in d.virtual_files:
        print(file.name, file.size)  # "docs\\report.pdf", 52311 (size can be None)
    d.save_all("inbox")  # saves them all, or file.save("inbox") for one file
```

To get the content in memory instead of saving it, use `file.read()` (bytes, or `None` for a
folder). Read each file once, with `read()` or `save()`: some applications cannot give the
same file a second time.

- `name` may contain folders. `save("inbox")` creates `inbox` and the sub folders from `name`
  inside it, and cleans the name, so "..\\x" or "C:\\x" cannot write outside `inbox`.
  Folders in the list are created as empty folders. Existing files are overwritten.
- `save()` streams the content to disk, so large files do not have to fit in memory;
  it returns the saved path, or `None` if the application could not provide the file.
- `size` is `None` when the application does not tell it (Chrome doesn't);
  after `save()`, `os.path.getsize(path)` gives it.
- Read or save them in `drop`: `name` and `size` stay available afterwards, the content does not.
- The same zip can arrive either way: archivers like WinRAR or 7-Zip unpack to a temporary folder
  and give real `files`, the zip folders built into Explorer give `virtual_files`.
- Real files are in `files`, not here, and the ".url" shortcut that browsers add to a dragged
  link is skipped (the link is in `url`).
- Low level: the content is the `FileContents` format (`d.get_bytes("FileContents", index=n)`),
  names and sizes are in `FileGroupDescriptorW`.


### Which formats does an application offer?

Run [Example №6](Examples/example6.py) and drag something onto its window: it lists every
format with its size and first bytes. Format names are the ones Windows uses, e.g.
`"CF_UNICODETEXT"`, `"HTML Format"`, `"PNG"`; `d.get_bytes(name)` reads any of them.
For the common formats use the ready properties (`text`, `html`, `url`, `files`,
`virtual_files`): they decode the bytes for you. Other formats are encoded the way each
application chooses. A few hints: text in `CF_UNICODETEXT` and in formats whose name ends with
`W` is UTF-16 (`raw.decode("utf-16-le")`), other text is usually UTF-8 or the system code page,
text usually ends with a `\0` byte, and the first bytes in Example №6 often show the type
(`\x89PNG` = PNG, `\xff\xd8\xff` = JPEG, `PK` = zip).

### Reference

| `get_drop_data()` property / method | Returns |
|---|---|
| `files`, `text` | list of paths / text, or `None` (`data` holds the files, or the text when there are no files) |
| `url` | `DropURL` (a `str`) with `.title` (`None` when unknown), or `None` |
| `html` | `DropHTML` (a `str`, the selected fragment) with `.source_url` and `.document` (the full HTML), or `None` |
| `virtual_files` | list of `VirtualFile` with `name`, `size`, `is_dir`, `index`, `read()`, `save(folder)`; empty when there are none |
| `save_all(folder)` | saves every virtual file, returns the saved paths |
| `formats` | every format offered: list of `FormatInfo(name, id, tymed, index)`; `tymed` is how the data is passed (1 = memory, 4 = stream) and `index` is `-1` for normal formats or the virtual file number; you can usually ignore both |
| `has(format, index=None)` | `True` if the application says it offers the format |
| `get_bytes(format, index=None, max_bytes=None)` | the raw bytes of a format, or `None`. `format` is a name or a number (`FormatInfo.id`); `index` selects a virtual file in `FileContents` (default 0), `-1` means the whole data (the default for other formats); `max_bytes` limits how much is read |

**Read the data inside the callbacks.** `get_drop_data()` returns the same object from
`drag_enter` until `drop` / `drag_leave`, and `None` outside of a drag. After the drop the other
application releases the data. If you keep a reference to the object (`d`), the values you
already read stay available, reading anything new raises `RuntimeError`. Reads with
`max_bytes`, `FileContents` and data larger than 4 MiB are not kept: use them inside the callback.

Inside the callbacks, a format the application cannot provide (or a closed application) gives `None`.
A `dpg_dnd.DropDataWarning` is issued when reading starts and then fails midway (the data would be
incomplete), or when a stream that cannot be rewound is read a second time. It is a normal
Python warning: `warnings.filterwarnings("ignore", category=dpg_dnd.DropDataWarning)` hides it.

Read large data (images, files) in `drop`, not in `drag_over`: some applications prepare it
on every request.

## Examples

The [Examples folder](Examples) goes from the simplest drop handler to several drop zones,
key handling and the format inspector.

## Development

```shell
pip install -e ".[test]"
pytest
```
