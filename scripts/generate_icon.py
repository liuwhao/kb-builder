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
    ink = "#45253B"

    def shape(points, fill):
        points = [(round(x * scale), round(y * scale)) for x, y in points]
        draw.polygon(points, fill=fill)

    # Three bound edges rise from left to right, retaining the silhouette of the original mark.
    for y, face, edge, heel in (
        (19, "#F2DFE9", "#A94571", "#79344F"),
        (10, "#F8E9EF", "#EA8BAE", "#AF456F"),
        (1, "#FFF8FA", "#D98CAA", "#9A4168"),
    ):
        profile = [(4, 22+y), (41, 6+y), (60, 14+y), (60, 21+y), (23, 38+y), (4, 30+y)]
        shape(profile, edge)
        shape([(4, 22+y), (23, 30+y), (23, 38+y), (4, 30+y)], heel)
        shape([(4, 22+y), (41, 6+y), (60, 14+y), (23, 31+y)], face)
        shape_outline = [(round(x*scale), round(v*scale)) for x, v in profile]
        draw.line([*shape_outline, shape_outline[0]], fill=ink,
                  width=max(1, round(scale*(1.8 if size <= 24 else 1.5))), joint="curve")

    # A bookmark crosses the top page and folds over its leading edge.
    shape([(24, 17), (32, 13.5), (48, 20.4), (40, 24.1)], "#902D59")
    shape([(40, 24.1), (48, 20.4), (48, 29.4), (44, 28.7), (40, 32.8)], "#AC3868")
    if size >= 40:
        shape([(12, 23.4), (22, 19.1), (23.8, 19.9), (13.8, 24.2)], "#B0849C")
        shape([(16, 25.2), (22.8, 22.3), (24.4, 23), (17.6, 25.9)], "#CCADBD")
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
