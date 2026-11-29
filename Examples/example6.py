"""Format inspector: shows every format a drag source offers.

Drag anything (a file, an image or a link from a browser, text from Word, a file from a zip)
into the window. The report is also printed to the console and can be copied with the button.
"""
import dearpygui.dearpygui as dpg

import DearPyGui_DragAndDrop as dpg_dnd

dpg.create_context()
dpg_dnd.initialize()
dpg.create_viewport(title="Drag and drop format inspector", width=900, height=600)

MAX_BYTES = 64 * 1024  # read at most this much of every format
PREVIEW = 120

with dpg.window() as window:
    status = dpg.add_text("Drag something into this window")
    dpg.add_button(label="Copy report", callback=lambda: dpg.set_clipboard_text(dpg.get_value(report)))
    report = dpg.add_input_text(multiline=True, readonly=True, width=-1, height=-1)
dpg.set_primary_window(window, True)


def describe_format(drop_data, info):
    indexes = [-1]
    if info.name == "FileContents":  # one entry per virtual file, see FileGroupDescriptorW
        descriptor = drop_data.get_bytes("FileGroupDescriptorW") or drop_data.get_bytes("FileGroupDescriptor")
        count = int.from_bytes(descriptor[:4], "little") if descriptor else 1
        indexes = range(min(count, 10))
    lines = []
    for index in indexes:
        raw = drop_data.get_bytes(info.id, index=index, max_bytes=MAX_BYTES)
        where = "" if index == -1 else " [index %d]" % index
        if raw is None:
            lines.append("   %s not readable as HGLOBAL/IStream" % where)
            continue
        size = "%d bytes%s" % (len(raw), " (truncated)" if len(raw) == MAX_BYTES else "")
        lines.append("   %s %s: %r" % (where, size, raw[:PREVIEW]))
    return lines


def drag_enter(data, keys):
    drop_data = dpg_dnd.get_drop_data()
    names = ", ".join(info.name for info in drop_data.formats) if drop_data else "-"
    dpg.set_value(status, "Drag in progress, formats: %s" % names)


def drop(data, keys):
    drop_data = dpg_dnd.get_drop_data()
    lines = ["data = %r" % (data,), "keys = %r" % (keys,), ""]
    if drop_data is not None:
        for info in drop_data.formats:
            lines.append("%s  (id %d, tymed %d, lindex %d)" % (info.name, info.id, info.tymed, info.index))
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
