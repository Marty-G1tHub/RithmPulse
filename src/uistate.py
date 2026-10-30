"""界面的小状态和纯逻辑：窗口位置、滚轮步数、DPI 缩放。

这里的函数不碰 Tk，方便在没有显示器的环境里测试（1.0.1）。
"""
from __future__ import annotations

import json
import os
import re
import tempfile
from pathlib import Path

WHEEL_NOTCH = 120  # Windows 一格滚轮的 delta
LINES_PER_NOTCH = 3  # 与 Windows 默认「一次滚动 3 行」一致

_GEOMETRY = re.compile(r"^(\d+)x(\d+)\+(-?\d+)\+(-?\d+)$")


def wheel_steps(pending: int, delta: int) -> tuple[int, int]:
    """把滚轮 delta 累加成整格。返回 (要滚的行数, 剩下没凑满一格的 delta)。

    鼠标一格是 ±120；精确式触摸板一次只给 ±8、±16 这类小值，
    以前用 int(delta / 120) 直接取整，触摸板永远滚不动。
    向下滚 delta 为负，返回的行数为正（与 Tk 的 yview scroll 同号）。
    """
    pending += delta
    notches = int(pending / WHEEL_NOTCH)  # 向零取整，余数保留到下一次
    pending -= notches * WHEEL_NOTCH
    return -notches * LINES_PER_NOTCH, pending


def scale(value: int, factor: float) -> int:
    """按 DPI 缩放像素值；factor 小于 1 时不缩小。"""
    return int(round(value * max(factor, 1.0)))


def row_height(available: int, preferred: int, minimum: int, rows: int) -> int:
    """服务器列表的行高：放得下就用标准行高，放不下就压缩，但不小于两行文字的高度。"""
    if rows <= 0 or available >= preferred * rows:
        return preferred
    return max(minimum, available // rows)


def parse_geometry(text: str) -> tuple[int, int, int, int] | None:
    match = _GEOMETRY.match(text or "")
    if not match:
        return None
    w, h, x, y = (int(g) for g in match.groups())
    return w, h, x, y


def title_bar_visible(x: int, y: int, w: int, monitors: list[tuple[int, int, int, int]]) -> bool:
    """窗口顶部那条（可以拖动的标题栏）是否至少有一部分落在某个显示器上。

    monitors 是 (left, top, right, bottom)。拔掉副屏后，存下来的坐标可能在屏幕外，
    这时不能照搬，否则窗口打开了却看不见。
    """
    bar = (x + 40, y, x + max(w - 40, 41), y + 30)  # 两侧各留 40 px，避免只剩一个角
    for left, top, right, bottom in monitors:
        if bar[0] < right and bar[2] > left and bar[1] < bottom and bar[3] > top:
            return True
    return False


def monitor_rects(fallback: tuple[int, int]) -> list[tuple[int, int, int, int]]:
    """所有显示器的工作区。非 Windows 或取不到时用主屏大小。"""
    try:
        import ctypes
        from ctypes import wintypes

        user32 = ctypes.windll.user32
        rects: list[tuple[int, int, int, int]] = []
        proc_type = ctypes.WINFUNCTYPE(
            wintypes.BOOL, wintypes.HMONITOR, wintypes.HDC, ctypes.POINTER(wintypes.RECT), wintypes.LPARAM
        )

        def collect(_mon, _hdc, rect, _data):
            r = rect.contents
            rects.append((r.left, r.top, r.right, r.bottom))
            return True

        user32.EnumDisplayMonitors.argtypes = [wintypes.HDC, ctypes.c_void_p, proc_type, wintypes.LPARAM]
        user32.EnumDisplayMonitors.restype = wintypes.BOOL
        if user32.EnumDisplayMonitors(None, None, proc_type(collect), 0) and rects:
            return rects
    except (AttributeError, OSError, ValueError):
        pass
    return [(0, 0, fallback[0], fallback[1])]


def state_path() -> Path:
    base = os.environ.get("LOCALAPPDATA") or tempfile.gettempdir()
    return Path(base) / "RithmPulse" / "window.json"


def load_state() -> dict:
    try:
        data = json.loads(state_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def save_state(data: dict) -> None:
    path = state_path()
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        os.replace(tmp, path)
    except OSError:
        pass


def restore_geometry(
    saved: str, minimum: tuple[int, int], screen: tuple[int, int], monitors: list[tuple[int, int, int, int]]
) -> str | None:
    """校验上次的窗口位置。坏数据、太小、标题栏不在任何屏幕上时返回 None（用默认）。"""
    parsed = parse_geometry(saved)
    if parsed is None:
        return None
    w, h, x, y = parsed
    w = min(max(w, minimum[0]), max(screen[0], minimum[0]))
    h = min(max(h, minimum[1]), max(screen[1], minimum[1]))
    if not title_bar_visible(x, y, w, monitors):
        return f"{w}x{h}"
    return f"{w}x{h}+{x}+{y}"
