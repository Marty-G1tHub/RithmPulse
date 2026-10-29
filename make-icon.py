# 生成 app.ico / app-256.png：纸色六边形 + 表盘针。需要 Pillow：python make-icon.py
import math
from pathlib import Path
from PIL import Image, ImageDraw

OUT = Path(__file__).resolve().parent / "app.ico"
PNG = Path(__file__).resolve().parent / "app-256.png"

PAPER = (235, 232, 225, 255)  # 纸色背景
INK = (22, 21, 19, 255)


def hex_pts(cx, cy, r):
    pts = []
    for i in range(6):
        a = math.radians(-90 + i * 60)
        pts.append((cx + r * math.cos(a), cy + r * math.sin(a)))
    return pts


def thick_segment(d, x0, y0, x1, y1, thick):
    a = math.atan2(y1 - y0, x1 - x0)
    qx, qy = -math.sin(a), math.cos(a)
    hw = thick / 2.0
    d.polygon(
        [
            (x0 + qx * hw, y0 + qy * hw),
            (x1 + qx * hw, y1 + qy * hw),
            (x1 - qx * hw, y1 - qy * hw),
            (x0 - qx * hw, y0 - qy * hw),
        ],
        fill=INK,
    )
    d.ellipse([x1 - hw, y1 - hw, x1 + hw, y1 + hw], fill=INK)


def draw(size):
    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    pad = max(1.0, size * 0.07)
    cx = cy = size / 2.0
    r = size / 2.0 - pad
    sw = max(1, int(round(size * 0.055)))
    if size < 32:
        # 1px polyline keeps the hex pointy. A cap closes the vertex the join skips.
        pts = hex_pts(cx, cy, r)
        d.polygon(pts, fill=PAPER)
        d.line(pts + [pts[0]], fill=INK, width=sw, joint="curve")
        x0, y0 = pts[0]
        cap = sw / 2.0
        d.ellipse([x0 - cap, y0 - cap, x0 + cap, y0 + cap], fill=INK)
        rr = r * 0.50
        stroke = 1.15 if size < 24 else 1.6
        d.ellipse([cx - rr, cy - rr, cx + rr, cy + rr], fill=INK)
        inn = rr - stroke
        d.ellipse([cx - inn, cy - inn, cx + inn, cy + inn], fill=PAPER)
        hr = max(0.8, inn * 0.38)
        d.ellipse([cx - hr, cy - hr, cx + hr, cy + hr], fill=INK)
        return img

    # Drawn twice, one vertex apart, so the
    # join the polyline skips at its start is covered by the other pass.
    pts = hex_pts(cx, cy, r)
    d.polygon(pts, fill=PAPER)
    d.line(pts + [pts[0]], fill=INK, width=sw)
    rot = pts[1:] + pts[:1]
    d.line(rot + [rot[0]], fill=INK, width=sw)

    rr = r * 0.46
    kw = max(2, int(round(size * 0.07)))
    d.ellipse([cx - rr, cy - rr, cx + rr, cy + rr], outline=INK, width=kw)

    # Hand at about 1 o'clock — a live reading, not a clock face.
    ang = math.radians(-58)
    length = rr * 0.72
    thick = max(2.0, size * 0.055)
    x1 = cx + math.cos(ang) * length
    y1 = cy + math.sin(ang) * length
    thick_segment(d, cx, cy, x1, y1, thick)
    hub = max(2.0, size * 0.045)
    d.ellipse([cx - hub, cy - hub, cx + hub, cy + hub], fill=INK)
    return img


# 30/36/60 match the Windows 11 taskbar slot (24px logical) at 125/150/250%.
# Sizes below 256 are BMP. PNG frames at those sizes are skipped by some shell
# extractors, which then scale the 16px image up and the taskbar goes soft.
sizes = [16, 20, 24, 30, 32, 36, 40, 48, 60, 64, 96, 128, 256]
imgs = [draw(s) for s in sizes]
imgs[-1].save(PNG)
imgs[-1].save(
    OUT,
    format="ICO",
    bitmap_format="bmp",
    sizes=[(s, s) for s in sizes],
    append_images=imgs[:-1],
)


def _largest_first(path: Path) -> None:
    """Directory order is what LoadImage(cx=0) returns. Keep 256 first."""
    import struct

    data = bytearray(path.read_bytes())
    count = struct.unpack_from("<H", data, 4)[0]
    entries = [bytes(data[6 + 16 * i : 22 + 16 * i]) for i in range(count)]
    entries.sort(key=lambda e: (e[0] or 256), reverse=True)
    for i, entry in enumerate(entries):
        data[6 + 16 * i : 22 + 16 * i] = entry
    path.write_bytes(data)


_largest_first(OUT)
print("wrote", OUT)
print("wrote", PNG)
