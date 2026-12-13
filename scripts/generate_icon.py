"""Regenerate the Windows icon frames and the matching workbench mark from one drawing."""

from io import BytesIO
from pathlib import Path
import struct

from PIL import Image, ImageDraw


SIZES = (16, 20, 24, 30, 32, 36, 40, 48, 60, 64, 72, 80, 96, 128, 256)
ASSETS = Path(__file__).resolve().parents[1] / "src" / "ragflow_kb_builder"


def render(size):
    scale = size * 8 / 64
    image = Image.new("RGBA", (size * 8, size * 8))
    draw = ImageDraw.Draw(image)
    def box(coords, radius, fill):
        draw.rounded_rectangle(tuple(round(x * scale) for x in coords), round(radius * scale), fill=fill)

    def shape(points, fill):
        draw.polygon([(round(x * scale), round(y * scale)) for x, y in points], fill=fill)

    # Stagger the bound edges so the stack is legible in the 16 px title bar.
    ink = "#582642"
    box((3, 14, 53, 62), 6, ink)
    box((5, 14, 51, 59), 4, "#BE5B78")
    box((9, 8, 57, 56), 5, ink)
    box((11, 10, 55, 53), 4, "#F2B2B8")
    box((15, 2, 61, 50), 5, ink)
    box((17, 4, 59, 48), 4, "#FFFAF6")
    shape([(40, 3), (52, 3), (52, 27), (46, 22), (40, 27)], "#A83253")
    if size >= 24:
        box((23, 31, 50, 34), 1.5, "#694257")
        box((23, 38, 42, 41), 1.5, "#AF8694")

    return image.resize((size, size), Image.Resampling.LANCZOS)


def main():
    entries = []
    payload = bytearray()
    for size in SIZES:
        frame = render(size)
        output = BytesIO()
        frame.save(output, "PNG", optimize=True)
        png = output.getvalue()
        if size == 32:
            (ASSETS / "workbench-mark.png").write_bytes(png)
        offset = 6 + len(SIZES) * 16 + len(payload)
        entries.append(struct.pack("<BBBBHHII", size % 256, size % 256, 0, 0, 1, 32, len(png), offset))
        payload.extend(png)
    (ASSETS / "workbench.ico").write_bytes(struct.pack("<HHH", 0, 1, len(entries)) + b"".join(entries) + payload)


if __name__ == "__main__":
    main()
