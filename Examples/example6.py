"""Format inspector: shows every format a drag source offers.

Drag anything (a file, an image or a link from a browser, text from Word, a file from a zip)
into the window. The report is also printed to the console and can be copied with the button.
"""
import sys

import dearpygui.dearpygui as dpg

import DearPyGui_DragAndDrop as dpg_dnd

dpg.create_context()
dpg_dnd.initialize()
dpg.create_viewport(title="Drag and drop format inspector", width=900, height=600)

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")  # non-ASCII text when the output is redirected

MAX_BYTES = 64 * 1024  # read at most this much of every format
PREVIEW = 120

with dpg.window() as window:
    status = dpg.add_text("Drag something into this window")
    dpg.add_button(label="Copy report", callback=lambda: dpg.set_clipboard_text(dpg.get_value(report)))
    report = dpg.add_input_text(multiline=True, readonly=True, width=-1, height=-1)
dpg.set_primary_window(window, True)


MAX_FILES = 50


def describe_format(drop_data, info):
    indexes = [-1]
    names = {}
    if info.name == "FileContents":
        # Raw view: FileGroupDescriptorW counts every entry, also the real files and the ".url"
        # shortcuts that virtual_files leaves out on purpose.
        descriptor = drop_data.get_bytes("FileGroupDescriptorW") or drop_data.get_bytes("FileGroupDescriptor")
        count = int.from_bytes(descriptor[:4], "little") if descriptor else 1
        indexes = range(min(count, MAX_FILES))
        names = {file.index: file.name for file in drop_data.virtual_files}
    lines = []
    for index in indexes:
        raw = drop_data.get_bytes(info.id, index=index, max_bytes=MAX_BYTES)
        where = "" if index == -1 else " [index %d%s]" % (index, " " + names[index] if index in names else "")
        if raw is None:
            lines.append("   %s not readable with get_bytes()" % where)
            continue
        size = "%d bytes%s" % (len(raw), " (truncated)" if len(raw) == MAX_BYTES else "")
        lines.append("   %s %s: %r" % (where, size, raw[:PREVIEW]))
    if len(indexes) == MAX_FILES:
        lines.append("    (only the first %d files)" % MAX_FILES)
    return lines


def drag_enter(data, keys):
    drop_data = dpg_dnd.get_drop_data()
    names = ", ".join(info.name for info in drop_data.formats) if drop_data else "-"
    dpg.set_value(status, "Drag in progress, formats: %s" % names)


def drop(data, keys):
    drop_data = dpg_dnd.get_drop_data()
    lines = ["data = %r" % (data,), "keys = %r" % (keys,)]
    if drop_data is not None:
        url, html = drop_data.url, drop_data.html
        lines += ["files = %r" % (drop_data.files,),
                  "text = %r" % (drop_data.text[:PREVIEW] if drop_data.text else None,),
                  "url = %r, title = %r" % (url, url.title if url else None),
                  "html = %r, source_url = %r" % (html[:PREVIEW] if html else None, html.source_url if html else None),
                  "virtual_files = %r" % (drop_data.virtual_files,),
                  ""]
        for info in drop_data.formats:
            lines.append("%s  (id %d, tymed %d, index %d)" % (info.name, info.id, info.tymed, info.index))
            lines.extend(describe_format(drop_data, info))
    text = "\n".join(lines)
    print(text, "\n" + "-" * 80)
    dpg.set_value(report, text)
    dpg.set_value(status, "Dropped, %d formats" % (len(drop_data.formats) if drop_data else 0))


dpg_dnd.set_drag_enter(drag_enter)
dpg_dnd.set_drop(drop)

dpg.setup_dearpygui()
dpg.show_viewport()
dpg.start_dearpygui()
dpg.destroy_context()
