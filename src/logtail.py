"""增量读日志：记住读到哪里，每次只读新追加的完整行。

文件变小（被截断）或被换成另一个文件时，从头重读并告诉调用方要重置状态。
CPython 在 Windows 上以共享读写方式打开文件，ATAS 写日志时也能读。
"""
from __future__ import annotations

import os
from pathlib import Path

CHUNK = 4 * 1024 * 1024


class LogTail:
    def __init__(self, path: Path) -> None:
        self.path = Path(path)
        self.pos = 0
        self._ident: tuple | None = None
        self._sig: tuple | None = None

    def _identity(self, st: os.stat_result) -> tuple:
        created = getattr(st, "st_birthtime", None)
        if created is None:
            created = st.st_ctime if os.name == "nt" else 0
        return (st.st_ino, created)

    def read_new(self) -> tuple[list[str], bool]:
        """返回 (新的完整行, 是否发生了截断或替换)。文件不存在时返回 ([], False)。"""
        try:
            st = self.path.stat()
        except OSError:
            return [], False
        reset = False
        ident = self._identity(st)
        if self._ident is not None and ident != self._ident:
            reset = True
            self.pos = 0
        if st.st_size < self.pos:
            reset = True
            self.pos = 0
        self._ident = ident
        sig = (st.st_size, st.st_mtime_ns)
        if not reset and sig == self._sig:
            return [], False
        lines: list[str] = []
        try:
            with open(self.path, "rb") as handle:
                handle.seek(self.pos)
                while True:
                    data = handle.read(CHUNK)
                    if not data:
                        break
                    cut = data.rfind(b"\n") + 1
                    if cut == 0:
                        # 这一块里没有换行：可能是一行特别长，或者还没写完。
                        if len(data) < CHUNK:
                            break
                        cut = len(data)
                    text = data[:cut].decode("utf-8", "replace")
                    lines.extend(text.splitlines())
                    self.pos += cut
                    if cut < len(data):
                        handle.seek(self.pos)
        except OSError:
            return lines, reset
        self._sig = sig
        return lines, reset
