"""版本号唯一来源是仓库根目录的 VERSION.txt；打包时一并带进 exe。"""
from __future__ import annotations

import sys
from pathlib import Path


def _read() -> str:
    roots = []
    if getattr(sys, "frozen", False):
        roots.append(Path(getattr(sys, "_MEIPASS", "")))
    roots.append(Path(__file__).resolve().parent.parent)
    for root in roots:
        path = root / "VERSION.txt"
        try:
            text = path.read_text(encoding="utf-8").strip()
        except OSError:
            continue
        if text:
            return text
    return "0.0.0.0"


VERSION = _read()
