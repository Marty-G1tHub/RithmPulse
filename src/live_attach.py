"""ATAS 已在运行时拉起 LiveProbe。不启动 ATAS，不改连接。

1.0 修复：
- S3：按 SHA256 判断要不要部署；先写临时文件再 os.replace；探针正在运行
  （exe 被占用）或复制失败时继续用旧文件，不让读取线程崩掉。
- G9：用 --parent 把自己的 pid 交给探针，监视器意外退出时探针自己退出。
- G11：探针启动后很快退出就指数退避（3 秒到 5 分钟），记下退出码。

1.0.3：
- 除了给人看的 note，再记一个结构化的 status（kind / code / text），底栏据此写明
  实时延迟读不到的具体原因（见 reasons.py）。
- 两个发行包的探针不同（自带 .NET 的大得多），部署到各自的子目录，互不覆盖：
  普通版 hooks/LiveProbe.exe（与 1.0.x 相同），-dotnet 版 hooks/dotnet/LiveProbe.exe。

1.0.11：
- 自有探针存活时直接返回 True，不再每 3 秒做全系统 CreateToolhelp32Snapshot 进程枚举
  （ATAS 退出时探针自身会立即写 no_atas 状态并等待重开）。
"""
from __future__ import annotations

import hashlib
import os
import subprocess
import sys
import threading
import time
from pathlib import Path

import diag
import version
from winproc import CREATE_NO_WINDOW, mutex_exists, process_running

# 与 LiveProbe 里的 MutexName 是同一把锁。兼容名，不随 RithmPulse 更名：
# 旧版 RithmicWatch 的探针也持有它，保证机器上同时只有一个探针在读 ATAS。
PROBE_MUTEX = "Local\\RithmicWatchLiveProbe"
ATAS_IMAGE = "OFT.PlatformX.exe"
BACKOFF_MIN = 3.0
BACKOFF_MAX = 300.0
QUICK_EXIT = 20.0
# apphost 找不到 .NET 运行时的退出码（无符号与有符号两种写法）。
FRAMEWORK_MISSING = {0x80008096, 0x80008096 - (1 << 32)}


def project_root() -> Path:
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent.parent


def bundled_probe() -> Path:
    if getattr(sys, "frozen", False) and hasattr(sys, "_MEIPASS"):
        cand = Path(sys._MEIPASS) / "hooks" / "LiveProbe.exe"
        if cand.is_file():
            return cand
    return project_root() / "hooks" / "LiveProbe.exe"


def deploy_dir(variant: str | None = None) -> Path:
    base = Path(os.environ.get("LOCALAPPDATA") or str(project_root())) / "RithmPulse" / "hooks"
    if (variant or version.VARIANT) == version.BUNDLED:
        return base / "dotnet"
    return base


def sha256_of(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def deploy(src: Path, dst: Path, probe_busy: bool) -> tuple[Path | None, str]:
    """把 src 部署到 dst。返回（可用的 exe 路径或 None, 说明）。"""
    if not src.is_file():
        if dst.is_file():
            return dst, "安装包里没有 LiveProbe.exe，沿用已部署的"
        return None, f"缺少 LiveProbe.exe: {src.name}"
    try:
        if dst.is_file() and sha256_of(dst) == sha256_of(src):
            return dst, "已是最新"
    except OSError as exc:
        diag.error("deploy.hash", exc)
    if dst.is_file() and probe_busy:
        return dst, "探针正在运行，暂用旧版本"
    tmp = dst.with_name(dst.name + f".{os.getpid()}.tmp")
    try:
        dst.parent.mkdir(parents=True, exist_ok=True)
        with open(src, "rb") as fin, open(tmp, "wb") as fout:
            for block in iter(lambda: fin.read(1 << 20), b""):
                fout.write(block)
        os.replace(tmp, dst)
        return dst, "已更新"
    except OSError as exc:
        diag.error("deploy.copy", exc)
        try:
            tmp.unlink()
        except OSError:
            pass
        if dst.is_file():
            return dst, "更新失败，沿用旧版本"
        return None, f"部署 LiveProbe 失败: {exc}"


class ProbeSupervisor:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._proc: subprocess.Popen | None = None
        self._started_at = 0.0
        self._next_try = 0.0
        self._backoff = BACKOFF_MIN
        self.note = ""
        # kind: "" 无问题 / no_atas / deploy / spawn / runtime / quick_exit / starting / external
        self.status: dict = {"kind": "", "code": None, "text": "", "since": 0.0, "retry_at": 0.0}

    def _set(self, kind: str, now: float, code: int | None = None, text: str = "") -> None:
        if kind != self.status["kind"] or code != self.status["code"]:
            self.status = {"kind": kind, "code": code, "text": text, "since": now, "retry_at": 0.0}
        else:
            self.status["text"] = text
        self.status["retry_at"] = self._next_try

    def snapshot_status(self) -> dict:
        with self._lock:
            return dict(self.status)

    def _external_running(self) -> bool:
        try:
            return mutex_exists(PROBE_MUTEX)
        except OSError:
            return False

    def _reap(self, now: float) -> None:
        proc = self._proc
        if proc is None or proc.poll() is None:
            return
        code = proc.returncode
        lived = now - self._started_at
        self._proc = None
        if lived < QUICK_EXIT:
            self._next_try = now + self._backoff
            self._backoff = min(self._backoff * 2, BACKOFF_MAX)
            hint = "（可能缺少 .NET 8 运行时 x64）" if code in FRAMEWORK_MISSING else ""
            self.note = f"LiveProbe 退出码 {code}{hint}，{int(self._backoff)} 秒内重试"
            self._set("runtime" if code in FRAMEWORK_MISSING else "quick_exit", now, code=code)
            diag.info(f"probe exited quickly code={code} lived={lived:.1f}s", key="probe-exit")
        else:
            self._backoff = BACKOFF_MIN
            self._set("", now)
            diag.info(f"probe exited code={code} lived={lived:.0f}s", key="probe-exit")

    def ensure_running(self) -> bool:
        with self._lock:
            now = time.monotonic()
            self._reap(now)
            # 1.0.11：自有探针活着就不再每 3 秒全系统枚举进程；ATAS 退出由探针自身写 no_atas
            if self._proc is not None:
                return True
            if not process_running(ATAS_IMAGE):
                self.note = "ATAS 未运行"
                self._set("no_atas", now)
                return False
            if self.status["kind"] == "no_atas":
                self._set("", now)
            if self._external_running():
                # 别的探针（例如旧版 RithmicWatch 的）持有锁。它在跑就不部署，免得替换正在用的 exe。
                self.note = ""
                self._set("external", now)
                return True
            if self.status["kind"] in ("starting", "external"):
                self._set("", now)
            if now < self._next_try:
                return False
            exe, why = deploy(bundled_probe(), deploy_dir() / "LiveProbe.exe", probe_busy=False)
            if exe is None:
                self.note = why
                self._next_try = now + BACKOFF_MAX
                self._set("deploy", now, text=why)
                return False
            env = dict(os.environ, DOTNET_DISABLE_GUI_ERRORS="1")
            try:
                self._proc = subprocess.Popen(
                    [str(exe), "--parent", str(os.getpid())],
                    cwd=str(exe.parent),
                    close_fds=True,
                    creationflags=CREATE_NO_WINDOW,
                    stdin=subprocess.DEVNULL,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    env=env,
                )
            except OSError as exc:
                diag.error("probe.spawn", exc)
                self.note = f"启动 LiveProbe 失败: {exc}"
                self._next_try = now + self._backoff
                self._backoff = min(self._backoff * 2, BACKOFF_MAX)
                self._set("spawn", now, code=getattr(exc, "winerror", None) or exc.errno, text=str(exc))
                return False
            self._started_at = now
            self.note = ""
            self._set("starting", now)
            return True

    def stop(self) -> None:
        with self._lock:
            proc, self._proc = self._proc, None
        if proc is None or proc.poll() is not None:
            return
        try:
            proc.terminate()
            proc.wait(timeout=2)
        except (OSError, subprocess.TimeoutExpired):
            try:
                proc.kill()
            except OSError:
                pass
