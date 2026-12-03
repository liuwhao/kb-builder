"""Style the workbench's real ttk combobox and its Tk-managed popup list."""

import sys
import tkinter as tk
from tkinter import font as tkfont

from .desktop_widgets import BERRY, BLUSH, EDGE, FONT, INK, MIST, MUTED, WHITE


def _chevron(root, scale, color, *, expanded=False):
    # The transparent image reserves a distinct click target inside the field.
    width, height = round(29 * scale), round(14 * scale)
    icon = tk.PhotoImage(master=root, width=width, height=height)
    arm = max(3, round(4.5 * scale))
    stroke = max(2, round(1.7 * scale))
    left = (width - 2 * arm - 1) // 2
    top = (height - arm - stroke) // 2
    for x in range(2 * arm + 1):
        y = top + (abs(x - arm) if expanded else arm - abs(x - arm))
        icon.put(color, to=(left+x, y, left+x+1, y+stroke))
    return icon


def _popup_font(root, scale):
    # Listbox derives row height from the font plus one pixel. Its selection-border
    # option would create a raised bevel around the entire highlighted row.
    family = "Segoe UI" if sys.platform == "win32" else tkfont.nametofont("TkTextFont", root=root).actual("family")
    font = tkfont.Font(root=root, family=family, size=11)
    size = 11
    while font.metrics("linespace") + 1 < round(26 * scale) and size < 20:
        size += 1
        font.configure(size=size)
    return font


def install_dropdowns(root, style):
    scale = max(.75, root.winfo_fpixels("1i") / 96)
    border = "#b6a9b2"
    hover = "#fbf6f8"
    disabled = "#776d75"
    style.configure("TCombobox", foreground=INK, fieldbackground=WHITE, bordercolor=border,
                    lightcolor=WHITE, darkcolor=WHITE, padding=(round(9*scale), round(5*scale)))
    style.map("TCombobox",
              foreground=[("disabled", disabled), ("readonly", INK)],
              fieldbackground=[("disabled", MIST), ("pressed", BLUSH), ("active", hover), ("readonly", WHITE)],
              bordercolor=[("disabled", EDGE), ("pressed", BERRY), ("focus", BERRY), ("active", "#98738a")],
              lightcolor=[("disabled", MIST), ("pressed", BERRY), ("focus", BERRY), ("active", hover)],
              darkcolor=[("disabled", MIST), ("pressed", BERRY), ("focus", BERRY), ("active", hover)],
              selectforeground=[("readonly", INK)], selectbackground=[("readonly", BLUSH)])
    style.configure("ComboboxPopdownFrame", relief="solid", borderwidth=max(1, round(scale)),
                    bordercolor=border, background=WHITE, lightcolor=WHITE, darkcolor=WHITE)
    # Popup lists are classic Tk Listboxes; ttk's style map only controls the closed field.
    root._workbench_popup_font = _popup_font(root, scale)
    for resource, value in {
        "font": root._workbench_popup_font, "background": WHITE, "foreground": INK,
        "selectBackground": BERRY, "selectForeground": WHITE,
        "selectBorderWidth": 0, "borderWidth": 0, "highlightThickness": 0,
    }.items():
        root.option_add("*TCombobox*Listbox." + resource, value, "startupFile")
    root.option_add("*TCombobox*ComboboxPopdown*TFrame.padding", (round(3*scale), round(3*scale)), "startupFile")
    root.option_add("*TCombobox.font", (FONT, 10), "startupFile")
    root.option_add("*TCombobox.height", 8, "startupFile")

    arrow = "Workbench.downarrow"
    if arrow not in style.element_names():
        normal = _chevron(root, scale, MUTED)
        focused = _chevron(root, scale, BERRY)
        opened = _chevron(root, scale, BERRY, expanded=True)
        idle = _chevron(root, scale, disabled)
        root._workbench_dropdown_icons = (normal, focused, opened, idle)
        style.element_create(arrow, "image", normal, ("disabled", idle), ("pressed", opened),
                             ("focus", focused), ("active", focused), sticky="")
        _keyboard_and_wheel(root)
    style.layout("TCombobox", [("Entry.field", {"sticky": "nswe", "children": [
        (arrow, {"side": "right", "sticky": "ns"}),
        ("Combobox.padding", {"sticky": "nswe", "children": [
            ("Combobox.textarea", {"sticky": "nswe"})]})]})])


def _keyboard_and_wheel(root):
    call = root.tk.call
    # Tk keeps popup display strings in their own list variable. Selection commits
    # the row index against the combobox's original values, including exact whitespace.
    # An en space supplies a half-em text inset without a bevel or an overlaid widget.
    pad_rows = """apply {{lb} {
        set cb [ttk::combobox::LBMaster $lb]
        upvar #0 [$lb cget -listvariable] display
        set display [lmap label [$cb cget -values] {string cat "\u2002" $label}]
    }} %W"""
    call("bind", "ComboboxListbox", "<Map>", "+" + pad_rows)
    post = call("bind", "TCombobox", "<Down>")
    if post:
        for sequence in ("<Alt-Down>", "<F4>"):
            call("bind", "TCombobox", sequence, post + "; break")
        # Editable comboboxes keep ordinary text insertion.
        insert = call("bind", "TCombobox", "<Key>")
        call("bind", "TCombobox", "<space>", f"if {{[%W instate readonly]}} {{{post}}} else {{{insert}}}; break")
    cancel = call("bind", "ComboboxListbox", "<Escape>")
    if cancel:
        for sequence in ("<Alt-Up>", "<F4>"):
            call("bind", "ComboboxListbox", sequence, cancel + "; break")
    for name in ("Home", "End"):
        move = call("bind", "Listbox", "<Control-" + name + ">")
        if move:
            call("bind", "ComboboxListbox", "<" + name + ">", move + "; break")

    # An unfocused selector in a scrolling form must not switch servers on hover.
    # A focused selector retains Tk's native wheel selection and event delivery.
    for sequence in ("<MouseWheel>", "<Button-4>", "<Button-5>"):
        scroll = call("bind", "TCombobox", sequence)
        if scroll:
            call("bind", "TCombobox", sequence,
                 f'if {{[focus -displayof %W] eq "%W" && ![%W instate disabled]}} {{{scroll}; break}}')
