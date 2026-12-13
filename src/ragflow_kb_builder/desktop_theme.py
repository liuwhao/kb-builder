"""Scalable artwork and stretchable image elements for native ttk controls."""

from __future__ import annotations

from PIL import Image, ImageDraw, ImageTk


def pixels(root, size):
    return max(1, round(size * float(root.tk.call("tk", "scaling")) * .75))


def _photo(root, key, size, paint):
    """Keep interpreter-local images alive for as long as Tk uses the theme."""
    cache = root.__dict__.setdefault("_workbench_art", {})
    physical = pixels(root, size)
    key = (key, physical)
    if key not in cache:
        side = size * 4
        canvas = Image.new("RGBA", (side, side))
        paint(ImageDraw.Draw(canvas), side)
        scaled = canvas.resize((physical, physical), Image.Resampling.LANCZOS)
        cache[key] = ImageTk.PhotoImage(scaled, master=root)
    return cache[key]


def symbol(root, name, ink, size=18):
    """Monoline action glyphs, always accompanied by a visible text label."""
    strokes = {
        "library": [[(3, 5), (8, 5), (8, 20), (3, 20), (3, 5)], [(11, 4), (11, 20)],
                    [(14, 6), (18, 5), (21, 19), (17, 20), (14, 6)]],
        "plug": [[(8, 3), (8, 8)], [(15, 3), (15, 8)], [(5, 8), (18, 8)],
                 [(6, 9), (6, 12), (8, 15), (10, 16), (13, 16), (16, 14), (17, 12), (17, 9)],
                 [(11.5, 16), (11.5, 21)]],
        "play": [[(7, 4), (19, 12), (7, 20), (7, 4)]],
        "history": [[(3, 5), (3, 10), (8, 10)], [(3.5, 9), (5, 6), (8, 4), (12, 3),
                     (16, 4), (19, 7), (21, 11), (20, 16), (17, 19), (13, 21), (9, 20), (6, 18)],
                    [(12, 7), (12, 12), (16, 14)]],
        "add": [[(12, 4), (12, 20)], [(4, 12), (20, 12)]],
        "folder": [[(3, 7), (3, 5), (9, 5), (12, 8), (21, 8), (21, 19), (3, 19), (3, 7)]],
        "paste": [[(8, 5), (5, 5), (5, 20), (19, 20), (19, 5), (16, 5)],
                  [(9, 3), (15, 3), (15, 7), (9, 7), (9, 3)], [(9, 11), (15, 11)], [(9, 15), (13, 15)]],
        "preview": [[(2, 12), (6, 7), (10, 5), (14, 5), (18, 7), (22, 12), (18, 17), (14, 19),
                     (10, 19), (6, 17), (2, 12)], [(9, 12), (10, 10), (13, 9), (15, 12), (13, 15), (10, 14), (9, 12)]],
        "chevron": [[(6, 10), (12, 16), (18, 10)]],
    }

    def paint(draw, side):
        scale = side / 24
        for points in strokes[name]:
            path = [(round(x * scale), round(y * scale)) for x, y in points]
            draw.line(path, fill=ink, width=max(1, round(1.8 * scale)), joint="curve")
    return _photo(root, ("symbol", name, ink), size, paint)


def file_icon(root, kind):
    ink, tint = {"sheet": ("#2f7554", "#e1f2e9"), "word": ("#346497", "#e4edf9"),
                 "pdf": ("#a24640", "#f9e9e5"), "slide": ("#a65a28", "#faeddf"),
                 "note": ("#963b65", "#f7e6ee"), "file": ("#6e5a82", "#eee9f4")}[kind]

    def paint(d, side):
        s = side / 28
        def line(points):
            d.line([(round(x*s), round(y*s)) for x, y in points], fill=ink, width=round(1.4*s), joint="curve")
        d.rounded_rectangle((0, 0, side-1, side-1), radius=6*s, fill=tint)
        line([(8, 5), (16, 5), (21, 10), (21, 23), (8, 23), (8, 5)])
        line([(16, 5), (16, 10), (21, 10)])
        if kind == "sheet":
            line([(10.5, 13), (18.5, 13), (18.5, 19.5), (10.5, 19.5), (10.5, 13)])
            line([(14, 13), (14, 19.5)])
            line([(10.5, 16), (18.5, 16)])
        elif kind == "slide":
            line([(12, 13), (17, 16), (12, 19), (12, 13)])
        else:
            line([(11, 14), (18, 14)])
            line([(11, 18), (16, 18)])
    return _photo(root, ("document", kind), 27, paint)


def empty_folder(root):
    def paint(d, side):
        s = side / 80
        def poly(points, fill):
            d.polygon([(int(x*s), int(y*s)) for x, y in points], fill=fill)
        def box(rect, fill):
            d.rounded_rectangle(tuple(int(v*s) for v in rect), radius=2*s, fill=fill)
        poly([(7, 31), (15, 25), (29, 25), (34, 30), (68, 30), (71, 34), (67, 60),
              (13, 64)], "#a95579")
        poly([(18, 23), (48, 15), (56, 47), (26, 54)], "#e8cbd9")
        box((32, 16, 62, 50), "#d5a8bb")
        box((30, 14, 60, 48), "#fffdfd")
        for y, width in [(22, 17), (27, 20), (32, 13)]:
            box((35, y, 35+width, y+1.6), "#b78d9f")
        poly([(9, 39), (72, 34), (68, 59), (14, 66)], "#8e315a")
        poly([(13, 41), (68, 36), (64, 56), (17, 62)], "#b45a81")
        box((23, 47, 36, 50), "#ffe8f0")
    return _photo(root, "empty-folder", 74, paint)


def _install_toggles(root, style, accent):
    for control in ("Checkbutton", "Radiobutton"):
        name = "kb." + control + ".indicator"
        def picture(selected, enabled, focus=False):
            def paint(d, side):
                bounds = (5, 5, side-6, side-6)
                fill = (accent if enabled else "#8f848d") if selected else "#ffffff"
                border = accent if enabled and (selected or focus) else "#a499a4"
                if control == "Checkbutton":
                    d.rounded_rectangle(bounds, radius=11, fill=fill, outline=border, width=5)
                    if selected:
                        d.line([(side*.27, side*.51), (side*.44, side*.67), (side*.74, side*.33)],
                               fill="white", width=7, joint="curve")
                else:
                    d.ellipse(bounds, fill=fill, outline=border, width=5)
                    if selected:
                        d.ellipse((side*.36, side*.36, side*.64, side*.64), fill="white")
            return _photo(root, (control, selected, enabled, focus), 18, paint)
        if name not in style.element_names():
            style.element_create(name, "image", picture(False, True),
                                 ("disabled", "selected", picture(True, False)),
                                 ("disabled", picture(False, False)), ("selected", picture(True, True)),
                                 ("focus", picture(False, True, True)), border=0, sticky="")
        prefix = "T" + control
        style.layout(prefix, [(control + ".padding", {"sticky": "nsew", "children": [
            (name, {"side": "left", "sticky": ""}), (control + ".focus", {"side": "left", "children": [
                (control + ".label", {"sticky": "w"})]})]})])

def _surface(root, fill, border, *, focus=False):
    # Tk tiles the centre of a nine-slice image. A four-pixel centre requires
    # hundreds of native drawing operations on ordinary Windows buttons.
    width, height = pixels(root, 144), pixels(root, 48)
    cache = root.__dict__.setdefault("_workbench_art", {})
    key = "surface", fill, border, focus, width, height
    if key not in cache:
        surface = Image.new("RGBA", (576, 192))
        ImageDraw.Draw(surface).rounded_rectangle((2, 2, 573, 189), radius=17, fill=fill,
                                                  outline=border, width=8 if focus else 4)
        cache[key] = ImageTk.PhotoImage(surface.resize((width, height), Image.Resampling.LANCZOS), master=root)
    return cache[key]


def install_controls(root, style):
    from .desktop_widgets import BERRY, BLUSH, EDGE, FONT, INK, MIST, MUTED, PLUM, SOFT, WHITE

    # Nine-slice elements stretch with translated labels and large fonts. All
    # buttons retain ttk's mouse, keyboard, focus and disabled behavior.
    palettes = {
        "Normal": (WHITE, "#fff8fb", "#f4e4ec", "#CFCED6", INK),
        "Primary": (BERRY, "#7e254f", "#671c40", BERRY, WHITE),
        "Soft": ("#F5E9EE", "#eed9e4", "#e9c9d9", "#F5E9EE", "#75274c"),
        "Quiet": (WHITE, "#f6f1f4", "#ece3ea", WHITE, MUTED),
        "Nav": (PLUM, "#493545", "#5a4052", PLUM, SOFT),
        "Current": ("#494352", "#634558", "#5a4052", "#494352", WHITE),
    }
    cap = pixels(root, 8)
    for role, (fill, hover, press, edge, ink) in palettes.items():
        name = role + ".TButton"
        element = "kb." + role + ".surface"
        nav = role in {"Nav", "Current"}
        focus_edge = "#f6b1d0" if nav or role == "Primary" else BERRY
        disabled_fill = PLUM if nav else "#f2eff1"
        if element not in style.element_names():
            style.element_create(element, "image", _surface(root, fill, edge),
                                 ("disabled", _surface(root, disabled_fill, disabled_fill)),
                                 ("pressed", _surface(root, press, press)),
                                 ("focus", _surface(root, fill, focus_edge, focus=True)),
                                 ("active", _surface(root, hover, edge)), border=cap, sticky="nsew",
                                 width=pixels(root, 20), height=pixels(root, 20))
        style.layout(name, [(element, {"sticky": "nsew", "children": [
            ("Button.padding", {"sticky": "nsew", "children": [("Button.label", {"sticky": "nsew"})]})]})])
        style.configure(name, padding=(pixels(root, 7), pixels(root, 3)), anchor="center",
                        background=PLUM if nav else WHITE, foreground=ink,
                        font=(FONT, 10, "bold" if role in {"Current", "Primary"} else "normal"))
        style.map(name, foreground=[("disabled", "#ac9caa" if nav else "#766d75")])

    border = "#C3C1CA"
    style.configure("TEntry", fieldbackground=WHITE, foreground=INK, bordercolor=border,
                    darkcolor=WHITE, lightcolor=WHITE, padding=(8, 6), insertcolor=INK)
    style.map("TEntry", bordercolor=[("invalid", "#b23544"), ("focus", BERRY), ("active", "#a58b9d")],
              fieldbackground=[("disabled", MIST)], foreground=[("disabled", MUTED)])
    style.configure("Treeview", borderwidth=0, relief="flat", rowheight=pixels(root, 39), background=WHITE,
                    fieldbackground=WHITE, foreground=INK, font=(FONT, 10))
    style.map("Treeview", background=[("selected", "#F5E9EE")], foreground=[("selected", "#512540")])
    style.configure("Treeview.Heading", background="#F5F5F8", foreground="#504D59", borderwidth=0,
                    lightcolor=EDGE, darkcolor=EDGE, relief="flat", padding=(6, 7), font=(FONT, 9, "bold"))
    style.map("Treeview.Heading", background=[("active", "#ebe4ea")])
    style.layout("Treeview", [("Treeview.treearea", {"sticky": "nsew"})])
    _install_toggles(root, style, BERRY)
    style.configure("Project.TMenubutton", background=WHITE, foreground=INK, font=(FONT, 10), padding=(8, 3))
    arrow = "kb.menu.chevron"
    if arrow not in style.element_names():
        style.element_create(arrow, "image", symbol(root, "chevron", MUTED, 15))
    style.layout("Project.TMenubutton", [("kb.Normal.surface", {"sticky": "nsew", "children": [
        ("Menubutton.padding", {"sticky": "nsew", "children": [
            (arrow, {"side": "right", "sticky": ""}), ("Menubutton.label", {"sticky": "w", "side": "left"})]})]})])
