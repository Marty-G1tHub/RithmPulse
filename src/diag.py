"""后台诊断日志。同一个错误每分钟只记一次，文件超过 1MB 就轮转（1.0 修复 P8）。"""
from __future__ import annotations

import os
import tempfile
import threading
import time
import traceback
from datetime import datetime
from pathlib import Path

LOG_NAME = "RithmPulse.log"
MAX_BYTES = 1024 * 1024
_lock = threading.Lock()
_last: dict[str, float] = {}
errors = 0


def log_path() -> Path:
    return Path(os.environ.get("TEMP") or tempfile.gettempdir()) / LOG_NAME


def _write(text: str) -> None:
    path = log_path()
    try:
        if path.is_file() and path.stat().st_size > MAX_BYTES:
            os.replace(path, path.with_suffix(".log.1"))
        with open(path, "a", encoding="utf-8") as handle:
            handle.write(datetime.now().strftime("%Y-%m-%d %H:%M:%S ") + text.rstrip() + "\n")
    except OSError:
        pass


def info(text: str, key: str | None = None, every: float = 60.0) -> None:
    with _lock:
        if key is not None:
            now = time.monotonic()
            if now - _last.get(key, -1e9) < every:
                return
            _last[key] = now
        _write(text)


def error(where: str, exc: BaseException | None = None) -> None:
    global errors
    with _lock:
        errors += 1
        key = where + ":" + (type(exc).__name__ if exc else "")
        now = time.monotonic()
        if now - _last.get(key, -1e9) < 60.0:
            return
        _last[key] = now
        detail = "".join(traceback.format_exception(exc)) if exc else ""
        _write(f"ERROR {where}: {detail}")
