"""窗口和任务栏图标。"""
from __future__ import annotations

import ctypes
import sys
from pathlib import Path

import tkinter as tk


def _icon_path() -> Path:
    if getattr(sys, "frozen", False):
        return Path(getattr(sys, "_MEIPASS", "")) / "app.ico"
    return Path(__file__).resolve().parent.parent / "app.ico"


def apply_window_icon(root: tk.Tk) -> None:
    """Give the taskbar the 256px image. iconbitmap leaves a 16px icon, which Windows scales up."""
    ico = _icon_path()
    if not ico.is_file() or not hasattr(ctypes, "windll"):
        return
    root.update_idletasks()
    user32 = ctypes.windll.user32
    user32.LoadImageW.argtypes = [
        ctypes.c_void_p,
        ctypes.c_wchar_p,
        ctypes.c_uint,
        ctypes.c_int,
        ctypes.c_int,
        ctypes.c_uint,
    ]
    user32.LoadImageW.restype = ctypes.c_void_p
    user32.SendMessageW.argtypes = [ctypes.c_void_p, ctypes.c_uint, ctypes.c_void_p, ctypes.c_void_p]
    user32.SendMessageW.restype = ctypes.c_void_p
    IMAGE_ICON = 1
    LR_LOADFROMFILE = 0x0010
    WM_SETICON = 0x0080
    ICON_SMALL, ICON_BIG = 0, 1

    def load(px: int):
        return user32.LoadImageW(None, str(ico), IMAGE_ICON, px, px, LR_LOADFROMFILE)

    hwnd = root.winfo_id()
    # Tk's winfo_id is a child. The taskbar reads the root window.
    try:
        user32.GetAncestor.argtypes = [ctypes.c_void_p, ctypes.c_uint]
        user32.GetAncestor.restype = ctypes.c_void_p
        top = user32.GetAncestor(hwnd, 2) or hwnd  # GA_ROOT
    except Exception:
        top = hwnd
    dpi = 96
    try:
        user32.GetDpiForWindow.argtypes = [ctypes.c_void_p]
        user32.GetDpiForWindow.restype = ctypes.c_uint
        dpi = user32.GetDpiForWindow(top) or 96
    except Exception:
        pass
    # ICON_SMALL2 replaces the big icon with that small bitmap, and the
    # taskbar then enlarges it. Leave SMALL2 unset. Big stays 256.
    small = max(16, int(round(16 * dpi / 96)))
    handles = []
    loaded = {}
    for which, px in ((ICON_BIG, 256), (ICON_SMALL, small)):
        handle = load(px)
        if not handle:
            continue
        user32.SendMessageW(top, WM_SETICON, which, handle)
        loaded[which] = handle
        handles.append(handle)
    # Windows may replace the window icon with the exe's small frame when the
    # window is shown. Pin the 256 image on the class as well.
    try:
        user32.SetClassLongPtrW.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_void_p]
        user32.SetClassLongPtrW.restype = ctypes.c_void_p
        if loaded.get(ICON_BIG):
            user32.SetClassLongPtrW(top, -14, loaded[ICON_BIG])  # GCLP_HICON
        if loaded.get(ICON_SMALL):
            user32.SetClassLongPtrW(top, -34, loaded[ICON_SMALL])  # GCLP_HICONSM
    except Exception:
        pass
    # 1.0 修复 P9：新句柄生效后释放上一轮的，避免每次重设都泄漏。
    old = getattr(root, "_icon_handles", [])
    user32.DestroyIcon.argtypes = [ctypes.c_void_p]
    for handle in old:
        if handle not in handles:
            user32.DestroyIcon(handle)
    root._icon_handles = handles
