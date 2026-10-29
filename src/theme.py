"""窗口用的纸色和字体。"""
from __future__ import annotations

import ctypes
import functools
import tkinter as tk

BG = "#EBE8E1"
SURFACE = "#F6F4EE"
INK = "#161513"
MUTED = "#7A756C"
FAINT = "#A8A398"
LINE = "#D4CFC5"
ACCENT = "#243F38"
ACCENT_SOFT = "#E3E8E5"
UPDATE = "#8C4620"
OK = "#3A5A47"
SELECT = "#E4E7E1"
PAPER = "#F4F1EA"


def enable_dpi() -> None:
    """Declare system DPI awareness before any window exists.

    An unaware process is bitmap-stretched, and the taskbar enlarges a
    96 DPI icon. Per-monitor v2 hangs this Tk build, so stay on system.
    """
    try:
        awareness = ctypes.c_int()
        if ctypes.windll.shcore.GetProcessDpiAwareness(None, ctypes.byref(awareness)) == 0:
            if awareness.value != 0:
                return
    except Exception:
        pass
    try:
        # 1 = PROCESS_SYSTEM_DPI_AWARE
        if ctypes.windll.shcore.SetProcessDpiAwareness(1) == 0:
            return
    except Exception:
        pass
    try:
        ctypes.windll.user32.SetProcessDPIAware()
    except Exception:
        pass


@functools.lru_cache(maxsize=1)
def _families() -> frozenset:
    """枚举一次系统字体就够了（1.0 修复 P9：以前每次取字体都枚举一遍）。"""
    try:
        import tkinter.font as tkfont

        return frozenset(tkfont.families())
    except Exception:
        return frozenset()


@functools.lru_cache(maxsize=None)
def _pick(*names: str) -> str:
    available = _families()
    for name in names:
        if name in available:
            return name
    return names[-1]


def font_cjk(size: int, weight: str = "normal") -> tuple:
    return (_pick("Microsoft YaHei UI", "Microsoft YaHei", "Segoe UI"), size, weight)


def font_display(size: int) -> tuple:
    return (_pick("Segoe UI Light", "Segoe UI", "Microsoft YaHei UI"), size)


def font_mono(size: int) -> tuple:
    return (_pick("Cascadia Mono", "Consolas", "Courier New"), size)


class Hairline(tk.Frame):
    def __init__(self, master) -> None:
        super().__init__(master, bg=LINE, height=1, highlightthickness=0)
        self.pack_propagate(False)
        self.grid_propagate(False)
