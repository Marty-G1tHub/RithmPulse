"""把 rlog、app 日志和 live 文件合成一个快照。只在读取线程里调用。

每个文件一个 LogTail，只读新追加的行（S1/P2）。快照每次深拷贝后交出去，
界面线程拿到的对象不会再被改（G4）。所有“多久以前”都用单调时钟（P4）。
1.0.11：
- LiveWatcher 近 5 分钟统计改为按行情源分桶，并在 Collector 过滤完 rithmic_down 后记录，避免双源混算或脏样本入队。
- 纯 dxFeed 会话（无活跃 Rithmic rlog）单独标记 dxfeed_only 并独立计会话时长，不再被旧 Rithmic 断开状态误导。
"""
from __future__ import annotations

import copy
import os
import tempfile
import time
from collections import deque
from datetime import datetime
from pathlib import Path

import parse
from logtail import LogTail

LIVE_NAME = "ATASX-rithmic-live.txt"  # 与 LiveProbe 约定的兼容名，不随更名改动
LIVE_ALIVE_SEC = 8.0
LIVE_STALE_MS = 60_000
LOG_STALE_SEC = 300
HISTORY_SEC = 300.0
MAX_APP_FILES = 7


def default_rlog_dir() -> Path:
    return Path(os.environ.get("APPDATA", "")) / "ATAS X" / "Connectors" / "Rithmic"


def default_app_dir() -> Path:
    return Path(os.environ.get("APPDATA", "")) / "ATAS X" / "Logs"


def default_live_path() -> Path:
    return Path(os.environ.get("TEMP") or tempfile.gettempdir()) / LIVE_NAME


def _created(path: Path) -> float | None:
    try:
        st = path.stat()
    except OSError:
        return None
    created = getattr(st, "st_birthtime", None)
    if created is None and os.name == "nt":
        created = st.st_ctime
    return created


class RlogWatcher:
    """当前会话的 rlog（含轮转出来的 .001、.002……，G8）。"""

    def __init__(self, folder: Path) -> None:
        self.folder = folder
        self._dir_sig: int | None = None
        self._files: list[Path] = []
        self.session_key = ""
        self.session_start: datetime | None = None
        self.state = parse.RlogState()
        self._tails: dict[Path, LogTail] = {}

    def _scan_dir(self) -> None:
        try:
            sig = self.folder.stat().st_mtime_ns
        except OSError:
            self._dir_sig, self._files = None, []
            return
        if sig == self._dir_sig:
            return
        self._dir_sig = sig
        sessions: dict[str, list[tuple[int, Path]]] = {}
        try:
            entries = list(os.scandir(self.folder))
        except OSError:
            entries = []
        mtimes: dict[str, float] = {}
        for entry in entries:
            key = parse.rlog_session_key(entry.name)
            if not key or not entry.is_file():
                continue
            sessions.setdefault(key[0], []).append((key[1], Path(entry.path)))
            try:
                mtimes[key[0]] = max(mtimes.get(key[0], 0.0), entry.stat().st_mtime)
            except OSError:
                pass
        if not sessions:
            self._files = []
            return
        latest = max(sessions, key=lambda k: (mtimes.get(k, 0.0), k))
        self._files = [p for _, p in sorted(sessions[latest])]
        if latest != self.session_key:
            self.session_key = latest
            self.session_start = parse.session_start(self._files[0].name, _created(self._files[0]))
            self._reset()

    def _reset(self) -> None:
        self.state = parse.RlogState()
        self._tails = {}

    def poll(self) -> None:
        self._scan_dir()
        for _ in range(2):
            restart = False
            for path in self._files:
                tail = self._tails.setdefault(path, LogTail(path))
                lines, reset = tail.read_new()
                if reset:
                    self._reset()
                    restart = True
                    break
                for line in lines:
                    self.state.feed(line)
            if not restart:
                return

    @property
    def source(self) -> str:
        return self._files[-1].name if self._files else ""


class AppWatcher:
    """ATAS app_YYYYMMDD.log，从会话当天起的几份（会话可能跨零点）。"""

    def __init__(self, folder: Path) -> None:
        self.folder = folder
        self._dir_sig: int | None = None
        self._names: list[str] = []
        self.not_before: datetime | None = None
        self._states: dict[Path, parse.AppState] = {}
        self._tails: dict[Path, LogTail] = {}

    def set_session(self, start: datetime | None) -> None:
        if start != self.not_before:
            self.not_before = start
            self._states = {}
            self._tails = {}

    def _scan_dir(self) -> list[Path]:
        try:
            sig = self.folder.stat().st_mtime_ns
        except OSError:
            return []
        if sig != self._dir_sig:  # 目录没变就不重新枚举（P3）
            self._dir_sig = sig
            try:
                self._names = sorted(
                    e.name for e in os.scandir(self.folder) if e.name.startswith("app_") and e.name.endswith(".log")
                )
            except OSError:
                self._names = []
        names = self._names
        if self.not_before is not None:
            day = self.not_before.strftime("%Y%m%d")
            names = [n for n in names if n[4:-4] >= day]
        return [self.folder / n for n in names[-MAX_APP_FILES:]]

    def poll(self) -> dict:
        files = self._scan_dir()
        for path in files:
            tail = self._tails.setdefault(path, LogTail(path))
            lines, reset = tail.read_new()
            if reset or path not in self._states:
                self._states[path] = parse.AppState(self.not_before)
            state = self._states[path]
            for line in lines:
                state.feed(line)
        merged = {"region": "", "median": None, "peak": None, "normal": False, "latency_stamp": None, "feed": ""}
        for path in files:  # 文件名按日期升序，后面的覆盖前面的
            got = self._states[path].to_dict()
            if got["region"]:
                merged["region"] = got["region"]
            if got["latency_stamp"] is not None and (
                merged["latency_stamp"] is None or got["latency_stamp"] >= merged["latency_stamp"]
            ):
                for key in ("median", "peak", "normal", "latency_stamp", "feed"):
                    merged[key] = got[key]
        return merged


class LiveWatcher:
    """LiveProbe 的输出。以序号是否在走判断探针是否活着，不看墙上时钟（P4）。"""

    def __init__(self, path: Path, clock=time.monotonic) -> None:
        self.path = path
        self.clock = clock
        self._seq: int | None = None
        self._seq_at = 0.0
        self._state = ""
        self._state_at = 0.0
        self._histories: dict[str, deque] = {}
        self.history: deque = deque()

    def _prune(self, now: float) -> None:
        for buf in self._histories.values():
            while buf and now - buf[0][0] > HISTORY_SEC:
                buf.popleft()

    def poll(self) -> dict | None:
        try:
            with open(self.path, "r", encoding="utf-8", errors="replace") as handle:
                text = handle.read(4096)
            mtime = self.path.stat().st_mtime
        except OSError:
            return None
        live = parse.parse_live_text(text)
        if live is None:
            return None
        now = self.clock()
        advanced = False
        if live["seq"] != self._seq:
            first = self._seq is None
            self._seq = live["seq"]
            if first and time.time() - mtime > LIVE_ALIVE_SEC:
                self._seq_at = now - LIVE_ALIVE_SEC - 1
            else:
                self._seq_at = now
                advanced = True
        self._prune(now)
        live["alive"] = now - self._seq_at <= LIVE_ALIVE_SEC
        live["ok"] = live["alive"] and self._usable(live)
        live["seq_advanced"] = advanced
        live["clock_now"] = now
        # 1.0.3：同一状态持续了多久（例如“正在扫描内存，已 40 秒”）。
        if live["state"] != self._state:
            self._state, self._state_at = live["state"], now
        live["state_sec"] = now - self._state_at
        return live

    def record(self, key: str, value: int, now: float | None = None) -> None:
        """1.0.11：按行情源分桶记录有效实时读数（过滤完 rithmic_down 后调用）。"""
        ts = self.clock() if now is None else now
        buf = self._histories.setdefault(key, deque())
        buf.append((ts, value))
        while buf and ts - buf[0][0] > HISTORY_SEC:
            buf.popleft()
        self.history = buf

    @staticmethod
    def _usable(live: dict) -> bool:
        if live["state"] != "ok" or not live["market"] or live["market"] <= 0:
            return False
        age = live["changed_age_ms"]
        return age is not None and age <= LIVE_STALE_MS

    def stats(self, key: str | None = None) -> dict | None:
        buf = self._histories.get(key) if key is not None else self.history
        values = [v for _, v in (buf or ())]
        if len(values) < 5:
            return None
        return {
            "p50": parse.percentile(values, 0.50),
            "p95": parse.percentile(values, 0.95),
            "max": max(values),
            "n": len(values),
        }


PROBE_STATE_NOTE = {
    "stale": "内存里的延迟一分钟没变，可能读到了旧对象，正在重新查找",
    "zero": "适配器读数为 0",
    "scanning": "正在扫描 ATAS 内存",
    "no_atas": "ATAS 未运行",
    "access_denied": "无法读取 ATAS 进程（权限不足，ATAS 可能以管理员身份运行）",
    "not_found": "没有找到延迟对象",
    "error": "探针出错，详见 ATASX-liveprobe.log",
    "incompatible": "ATAS 版本不兼容，找不到延迟对象的类型",
}


class Collector:
    def __init__(self, rlog_dir=None, app_dir=None, live_path=None, clock=time.monotonic, now=datetime.now) -> None:
        self.rlog = RlogWatcher(Path(rlog_dir) if rlog_dir else default_rlog_dir())
        self.app = AppWatcher(Path(app_dir) if app_dir else default_app_dir())
        self.live = LiveWatcher(Path(live_path) if live_path else default_live_path(), clock)
        self.now = now
        self._dxfeed_started: datetime | None = None

    @staticmethod
    def _live_sources(live: dict | None, log_feed: str, rithmic_down: bool) -> tuple[list[dict], dict | None]:
        """1.0.9：把实时文件里各行情源整理成列表，主读数排第一。
        名字以实时探针为准，日志名不会覆盖它；只有一个源且探针没认出名字时，才借用 app 日志里最近的连接器名。
        Rithmic 行情断开时，Rithmic 和认不出的源不采用，dxFeed 照常（1.0.7 起的规则）。"""
        if not live or not live.get("ok"):
            return [], None
        rows = [r for r in live.get("sources") or [live] if LiveWatcher._usable(r)]
        if not rows:
            return [], None
        main_row = rows[-1] if rows[-1]["seq"] == live["seq"] and rows[-1]["stamp"] == live["stamp"] else None
        out = []
        for row in rows:
            item = dict(row)
            item["feed_from"] = "live" if row.get("feed") else ""
            if not item.get("feed") and len(rows) == 1 and log_feed:
                item["feed"], item["feed_from"] = log_feed, "log"
            item["kind"] = parse.feed_kind(item.get("feed") or "") if item.get("feed") else ""
            item["main"] = row is main_row
            if rithmic_down and item["kind"] != "dxFeed":
                continue
            out.append(item)
        if not out:
            return [], None
        primary = next((i for i in out if i["main"]), None)
        if primary is None:
            primary = next((i for i in out if i["kind"] == "dxFeed"), out[-1])
        ordered = [primary] + [i for i in out if i is not primary]
        return ordered, primary

    @staticmethod
    def _bucket_key(src: dict) -> str:
        return src.get("kind") or src.get("feed") or "default"

    def poll(self) -> dict:
        self.rlog.poll()
        self.app.set_session(self.rlog.session_start)
        app = self.app.poll()
        live = self.live.poll()
        now = self.now()
        snap = self.rlog.state.to_dict()
        plants = snap["plants"]
        snap["region"] = app["region"]
        snap["peak"] = None
        snap["normal"] = False
        app_feed = app.get("feed") or ""
        rithmic_down = parse.market_down(plants)
        sources, primary = self._live_sources(live, app_feed, rithmic_down)
        use_live = primary is not None
        if use_live:
            feed, feed_from = primary["feed"], primary["feed_from"]
        else:
            feed, feed_from = app_feed, ("log" if app_feed else "")
        snap["latency_feed"] = feed
        snap["latency_feed_kind"] = parse.feed_kind(feed)
        snap["latency_feed_from"] = feed_from
        # 1.0.9：每个行情源各自的实时读数（主读数在第一个）；不用实时时为空
        snap["sources"] = [
            {k: src[k] for k in ("feed", "kind", "market", "last", "peak")} for src in sources
        ]
        stats_key: str | None = None
        if use_live:
            snap["median"] = primary["market"]
            orders = primary.get("orders")
            snap["orders"] = orders if orders and orders > 0 else None
            snap["latency_at"] = primary["stamp"][11:19]
            snap["latency_source"] = "live"
            snap["latency_age"] = None
            snap["latency_stale"] = False
            snap["last"] = primary.get("last")
            if primary.get("peak") is not None:
                snap["peak"] = primary["peak"]
            stats_key = self._bucket_key(primary)
            if live and live.get("seq_advanced"):
                ts = live.get("clock_now")
                for src in sources:
                    self.live.record(self._bucket_key(src), src["market"], now=ts)
                # 确保 self.history 指向当前主源
                self.live.history = self.live._histories.get(stats_key, self.live.history)
        else:
            snap["median"] = app["median"]
            snap["orders"] = None
            snap["peak"] = app["peak"]
            snap["last"] = None
            snap["normal"] = app["normal"]
            stamp = app["latency_stamp"]
            snap["latency_at"] = stamp.strftime("%H:%M:%S") if stamp else ""
            snap["latency_source"] = "log" if app["median"] is not None else ""
            age = (now - stamp).total_seconds() if stamp else None
            snap["latency_age"] = age
            snap["latency_stale"] = age is not None and age > LOG_STALE_SEC
        down = bool(live and live["ok"]) and rithmic_down and not use_live
        snap["stats"] = self.live.stats(stats_key)
        probe_state = live["state"] if live and live["alive"] else ""
        note = PROBE_STATE_NOTE.get(probe_state, "")
        if down:
            note = "行情连接已断开，不采用内存读数"
        snap["probe_state"] = probe_state
        snap["probe_state_sec"] = int(live["state_sec"]) if probe_state else None
        snap["live_market_down"] = down
        snap["probe_note"] = note
        # 1.0.11：纯 dxFeed 实时会话（无活跃 Rithmic 连接）不借用旧 Rithmic 断开状态或旧会话起点
        rlog_word, _ = parse.overall(plants)
        dxfeed_only = bool(
            use_live and sources and all(s["kind"] == "dxFeed" for s in sources)
            and (not self.rlog.source or rithmic_down or rlog_word in ("等待日志", "已断开"))
        )
        if dxfeed_only:
            if self._dxfeed_started is None:
                self._dxfeed_started = now
        elif not (use_live and any(s["kind"] == "dxFeed" for s in sources)):
            self._dxfeed_started = None
        snap["dxfeed_only"] = dxfeed_only
        start = self._dxfeed_started if dxfeed_only else self.rlog.session_start
        snap["latency_started"] = start.strftime(parse.STAMP_FMT) if start else ""
        snap["source"] = self.rlog.source
        snap["when"] = now.strftime("%H:%M:%S")
        return copy.deepcopy(snap)
