"""版本号唯一来源是仓库根目录的 VERSION.txt；打包时一并带进 exe。"""
from __future__ import annotations

import sys
from pathlib import Path


def _roots() -> list[Path]:
    roots = []
    if getattr(sys, "frozen", False):
        roots.append(Path(getattr(sys, "_MEIPASS", "")))
    roots.append(Path(__file__).resolve().parent.parent)
    return roots


def _read() -> str:
    for root in _roots():
        path = root / "VERSION.txt"
        try:
            text = path.read_text(encoding="utf-8").strip()
        except OSError:
            continue
        if text:
            return text
    return "0.0.0.0"


# 1.0.3：同一版本发两个包。standard 的探针依赖本机 .NET 8 运行时；
# dotnet 的探针自带运行时（-dotnet.exe）。构建时写进 variant.txt 一并打包，从源码运行算 standard。
STANDARD = "standard"
BUNDLED = "dotnet"


def _variant() -> str:
    if not getattr(sys, "frozen", False):
        return STANDARD
    try:
        text = (Path(getattr(sys, "_MEIPASS", "")) / "variant.txt").read_text(encoding="utf-8").strip().lower()
    except OSError:
        return STANDARD
    return BUNDLED if text == BUNDLED else STANDARD


def exe_name(version: str, variant: str) -> str:
    """Release 里对应的文件名，提示用户改下哪个包时用。"""
    return f"RithmPulse-{version}-dotnet.exe" if variant == BUNDLED else f"RithmPulse-{version}.exe"


VERSION = _read()
VARIANT = _variant()
