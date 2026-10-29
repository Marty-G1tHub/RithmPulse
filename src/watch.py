"""ATAS Rithmic 连接监视。只读日志；ATAS 已打开时附着实时延迟。"""
from __future__ import annotations

import os
import tempfile
import queue
import sys
import threading
import time
from datetime import datetime
from pathlib import Path

import tkinter as tk

import diag
import parse
from collector import Collector
from live_attach import ProbeSupervisor
from sntp import ClockMonitor
from theme import (
    ACCENT,
    ACCENT_SOFT,
    BG,
    FAINT,
    INK,
    MUTED,
    OK,
    SELECT,
    SURFACE,
    UPDATE,
    Hairline,
    enable_dpi,
    font_cjk,
    font_display,
    font_mono,
)
from version import VERSION

# 兼容名，不随 RithmPulse 更名：与已安装的旧版 RithmicWatch 共用这把互斥体，
# 新旧版不会同时运行（两个窗口会各自拉探针、抢同一个 live 文件）。
MUTEX_NAME = "Local\\ATASXRithmicWatch"
TONE = {"bad": UPDATE, "ok": OK, "ink": INK, "muted": MUTED}


def window_title() -> str:
    return f"RithmPulse  {VERSION}"


def blank_snapshot() -> dict:
    return {
        "plants": parse.blank_plants(),
        "addrs": {},
        "subscribed": [],
        "region": "",
        "median": None,
        "peak": None,
        "normal": False,
        "orders": None,
        "latency_at": "",
        "latency_source": "",
        "latency_age": None,
        "latency_stale": False,
        "stats": None,
        "probe_state": "",
        "probe_note": "",
        "latency_started": "",
        "source": "",
        "when": "",
    }


class WatchApp:
    ROW = 64

    def __init__(self, root: tk.Tk) -> None:
        self.root = root
        # 1.0 修复 P1：首次读盘交给读取线程，界面先用空快照立刻出来。
        self.snap = blank_snapshot()
        self.clock_offset_ms: int | None = None
        self.probe_note = ""
        self._page_drawn = None
        self.selected = 0
        self._events: queue.Queue = queue.Queue()
        self._last_size = (0, 0)
        self._list_drawn = None
        root.title(window_title())
        root.configure(bg=BG)
        root.geometry("960x640")
        root.minsize(760, 520)
        self._build()
        self._paint()
        root.after(300, self._pump)
        root.bind("<MouseWheel>", self._wheel)

    def _build(self) -> None:
        top = tk.Frame(self.root, bg=BG)
        top.pack(fill="x", padx=28, pady=(18, 10))
        tk.Label(top, text="Rithmic", bg=BG, fg=INK, font=font_display(20)).pack(side="left")
        self.sub = tk.Label(top, text="", bg=BG, fg=MUTED, font=font_cjk(10))
        self.sub.pack(side="right", pady=(8, 0))
        Hairline(self.root).pack(fill="x")

        tool = tk.Frame(self.root, bg=BG)
        tool.pack(fill="x", padx=28, pady=12)
        # 右侧是非重点：来源芯片、登陆时长。先占位，避免和左侧数字叠在一起。
        since_box = tk.Frame(tool, bg=BG)
        since_box.pack(side="right")
        tk.Label(since_box, text="登陆时长", bg=BG, fg=FAINT, font=font_cjk(9)).pack(side="left")
        self.since = tk.Label(since_box, text="—", bg=BG, fg=MUTED, font=font_mono(10), width=8, anchor="e")
        self.since.pack(side="left", padx=(8, 0))
        self._since_text = ""
        self.chip = tk.Label(tool, text="等待延迟", bg=SELECT, fg=MUTED, font=font_cjk(9), padx=10, pady=4)
        self.chip.pack(side="right", padx=(0, 18))
        focus = tk.Frame(tool, bg=BG)
        focus.pack(side="left")
        self.status_word = tk.Label(focus, text="", bg=BG, fg=INK, font=font_cjk(14))
        self.status_word.pack(side="left")
        self.lat_caption = tk.Label(focus, text="延迟", bg=BG, fg=MUTED, font=font_cjk(10))
        self.lat_caption.pack(side="left", padx=(18, 8))
        self.lat_value = tk.Label(focus, text="—", bg=BG, fg=INK, font=font_cjk(14))
        self.lat_value.pack(side="left")

        body = tk.Frame(self.root, bg=BG)
        body.pack(fill="both", expand=True, padx=28, pady=(0, 8))
        body.grid_columnconfigure(0, weight=1)
        body.grid_columnconfigure(1, weight=0, minsize=320)
        body.grid_rowconfigure(0, weight=1)

        self.list = tk.Canvas(body, bg=SURFACE, highlightthickness=0, bd=0, yscrollincrement=self.ROW)
        self.list.grid(row=0, column=0, sticky="nsew", padx=(0, 16))
        self.list.bind("<Configure>", self._on_list_configure)
        self.list.bind("<Button-1>", self._on_click)

        page = tk.Frame(body, bg=SURFACE, width=320)
        page.grid(row=0, column=1, sticky="nsew")
        page.grid_propagate(False)
        page.grid_columnconfigure(0, weight=1)
        page.grid_rowconfigure(3, weight=1)
        self.page_title = tk.Label(page, text="", bg=SURFACE, fg=INK, font=font_cjk(16), anchor="w")
        self.page_title.grid(row=0, column=0, sticky="ew", padx=22, pady=(22, 6))
        focus_page = tk.Frame(page, bg=SURFACE)
        focus_page.grid(row=1, column=0, sticky="ew", padx=22, pady=(0, 12))
        focus_page.grid_columnconfigure(0, weight=1)
        self.page_status = tk.Label(focus_page, text="", bg=SURFACE, fg=INK, font=font_cjk(14), anchor="w")
        self.page_status.grid(row=0, column=0, sticky="ew")
        self.page_reason = tk.Label(
            focus_page,
            text="",
            bg=SURFACE,
            fg=UPDATE,
            font=font_cjk(10),
            anchor="w",
            justify="left",
            wraplength=270,
        )
        self.page_reason.grid(row=1, column=0, sticky="ew", pady=(6, 0))
        self.page_reason.grid_remove()
        Hairline(page).grid(row=2, column=0, sticky="ew", padx=22, pady=(0, 10))
        self.page_body = tk.Text(
            page,
            bg=SURFACE,
            fg=MUTED,
            font=font_cjk(10),
            relief="flat",
            wrap="word",
            padx=22,
            pady=4,
            highlightthickness=0,
            cursor="arrow",
        )
        self.page_body.grid(row=3, column=0, sticky="nsew")
        self.page_body.configure(state="disabled")
        self.page_tag_ready = False

        Hairline(self.root).pack(fill="x")
        self.foot = tk.Label(self.root, text="", bg=BG, fg=FAINT, font=font_cjk(9), anchor="w")
        self.foot.pack(fill="x", padx=28, pady=(8, 14))

    def _on_list_configure(self, event) -> None:
        size = (event.width, event.height)
        if size == self._last_size:
            return
        self._last_size = size
        self._paint_list()

    def _wheel(self, event) -> None:
        x, y = self.root.winfo_pointerxy()
        widget = self.root.winfo_containing(x, y)
        if widget is self.list:
            self.list.yview_scroll(int(-event.delta / 120), "units")

    def _on_click(self, event) -> None:
        row = int(self.list.canvasy(event.y) // self.ROW)
        if 0 <= row < len(parse.PLANTS):
            self.selected = row
            self._paint()

    def _pump(self) -> None:
        if not self.root.winfo_exists():
            return
        changed = False
        try:
            while True:
                self.snap = self._events.get_nowait()
                changed = True
        except queue.Empty:
            pass
        try:
            if changed:
                self._paint()
            self._tick_login()
        except Exception as exc:  # 1.0 修复 P8：不再静默吞掉，写进诊断日志
            diag.error("ui.paint", exc)
        if self.root.winfo_exists():
            self.root.after(300, self._pump)

    def _tick_login(self) -> None:
        started = (self.snap or {}).get("latency_started") or ""
        try:
            start = datetime.strptime(started, parse.STAMP_FMT) if started else None
        except ValueError:
            start = None
        text = parse.format_login(start)
        if text == self._since_text:
            return
        self._since_text = text
        self.since.configure(text=text)

    def _paint(self) -> None:
        snap = self.snap
        word, tone = parse.overall(snap["plants"])
        color = TONE[tone]
        region = snap.get("region") or "未选择服务器"
        self.sub.configure(text=region)
        src = snap.get("latency_source") or ""
        if src == "live":
            self.chip.configure(text="实时延迟", bg=ACCENT_SOFT, fg=ACCENT)
        elif src == "log":
            self.chip.configure(text="日志记录", bg=SELECT, fg=MUTED)
        else:
            self.chip.configure(text="等待延迟", bg=SELECT, fg=MUTED)
        self.status_word.configure(text=word, fg=color)
        if snap.get("median") is None:
            self.lat_value.configure(text="等待采样", fg=MUTED)
        elif src == "log":
            # 1.0 修复 G12：日志值只在异常或恢复时写，标出它是多久以前的；恢复后显示“正常”。
            age = parse.format_age(snap.get("latency_age"))
            if snap.get("normal"):
                text = f"正常（{snap['median']} ms · {age}）"
            else:
                text = f"{snap['median']} ms · {age}"
            self.lat_value.configure(text=text, fg=MUTED if snap.get("latency_stale") or snap.get("normal") else INK)
        else:
            self.lat_value.configure(text=f"{snap['median']} ms", fg=INK)
        self._tick_login()
        # 连接状态没变就不要整表重画。延迟数字每秒都在变，那是工具栏上的另一个数。
        if self._list_token() != self._list_drawn:
            self._paint_list()
        self._paint_page()
        source = snap.get("source") or "还没有 Rithmic 日志"
        mode = "live" if src == "live" else ("log" if src == "log" else "—")
        extra = []
        note = snap.get("probe_note") or self.probe_note
        if note:
            extra.append(note)
        errors = snap.get("errors") or 0
        if errors:
            extra.append(f"后台错误 {errors} 次，见 %TEMP%\\{diag.LOG_NAME}")
        tail = ("    " + "    ".join(extra)) if extra else ""
        self.foot.configure(text=f"{source}    {snap.get('when', '')}    v{VERSION}    {mode}{tail}")

    def _list_token(self) -> tuple:
        plants = self.snap["plants"]
        return (
            self.selected,
            self._last_size,
            tuple(
                (plants[n]["code"], plants[n]["status"], plants[n]["peer"], plants[n]["port"])
                for n in parse.PLANTS
            ),
        )

    def _paint_list(self) -> None:
        canvas = self.list
        canvas.delete("all")
        width = max(canvas.winfo_width(), 280)
        plants = self.snap["plants"]
        for index, name in enumerate(parse.PLANTS):
            item = plants[name]
            y = index * self.ROW
            bg = SELECT if index == self.selected else SURFACE
            canvas.create_rectangle(0, y, width, y + self.ROW, fill=bg, width=0)
            canvas.create_text(18, y + 18, text=name, anchor="w", fill=INK, font=font_cjk(12))
            peer = item["peer"]
            port = item["port"]
            sub = f"{peer}:{port}" if peer else "—"
            canvas.create_text(18, y + 40, text=sub, anchor="w", fill=MUTED, font=font_mono(9))
            tone = UPDATE if item["code"] in parse.BAD else OK if item["code"] == "LoginComplete" else MUTED
            canvas.create_text(width - 18, y + 28, text=item["status"], anchor="e", fill=tone, font=font_cjk(10))
        canvas.configure(scrollregion=(0, 0, width, self.ROW * len(parse.PLANTS)))
        self._list_drawn = self._list_token()

    def _paint_page(self) -> None:
        name = parse.PLANTS[self.selected]
        item = self.snap["plants"][name]
        self.page_title.configure(text=name)
        tone = UPDATE if item["code"] in parse.BAD else OK if item["code"] == "LoginComplete" else MUTED
        self.page_status.configure(text=item["status"], fg=tone)
        reason = item["reason"] if item["code"] in parse.BAD else ""
        if reason:
            self.page_reason.configure(text=reason)
            self.page_reason.grid()
        else:
            self.page_reason.grid_remove()
        peer = f"{item['peer']}:{item['port']}" if item["peer"] else "—"
        src = self.snap.get("latency_source") or ""
        lat = self.snap.get("median")
        peak = self.snap.get("peak")
        orders = self.snap.get("orders")
        order_text = f"{orders} ms" if isinstance(orders, int) and orders > 0 else "未采样"
        addr_bits = []
        for key, label in parse.ADDR_LABEL.items():
            raw = self.snap["addrs"].get(key)
            if raw:
                addr_bits.append(f"{label}  {parse.first_host(raw)}")
        symbols = list(self.snap["subscribed"])
        if not symbols:
            subscribed = "—"
        elif len(symbols) <= 6:
            subscribed = "  ".join(symbols)
        else:
            subscribed = "  ".join(symbols[:6]) + f"    共 {len(symbols)} 个"
        at = self.snap.get("latency_at") or "—"
        if src == "log" and self.snap.get("latency_age") is not None:
            at = f"{at}（{parse.format_age(self.snap['latency_age'])}）"
        stats = self.snap.get("stats")
        stats_text = f"p50 {stats['p50']} · p95 {stats['p95']} · 最大 {stats['max']} ms" if stats else "—"
        offset = self.snap.get("clock_offset_ms")
        offset_text = f"{offset:+d} ms" if isinstance(offset, int) else "—"
        lines = [
            ("行情延迟", f"{lat} ms" if lat is not None else "—"),
            ("峰值", f"{peak} ms" if peak is not None and src != "live" else "—"),
            ("采样", at),
            ("近 5 分钟（实时）", stats_text),
            ("本机时钟偏移", offset_text),
            ("订单延迟", order_text),
            ("延迟来源", "实时探针" if src == "live" else ("app 日志" if src == "log" else "—")),
            ("对端", peer),
            ("连接点", item["agent"] or "—"),
            ("配置域名", "\n".join(addr_bits) if addr_bits else "—"),
            ("已订阅", subscribed),
        ]
        token = (self.selected, tuple(lines))
        if token == self._page_drawn:  # 内容没变就不重建，免得打断选中文字（P9）
            return
        self._page_drawn = token
        text = self.page_body
        text.configure(state="normal")
        text.delete("1.0", "end")
        if not self.page_tag_ready:
            text.tag_configure("k", foreground=FAINT, font=font_cjk(9))
            text.tag_configure("q", foreground=MUTED, font=font_cjk(10), spacing3=8)
            self.page_tag_ready = True
        for label, value in lines:
            text.insert("end", label + "\n", "k")
            text.insert("end", value + "\n", "q")
        text.configure(state="disabled")


def reader(events: queue.Queue, stop: threading.Event, probe: ProbeSupervisor, clock: ClockMonitor) -> None:
    collector = Collector()
    last = None
    last_attach = -1e9
    while not stop.is_set():
        try:
            snap = collector.poll()
            now = time.monotonic()
            if snap.get("latency_source") != "live" and now - last_attach > 3.0:
                last_attach = now
                probe.ensure_running()
            if not snap.get("probe_note") and probe.note:
                snap["probe_note"] = probe.note
            snap["clock_offset_ms"] = clock.offset_ms
            snap["errors"] = diag.errors
            # 1.0 修复 G3：比较整个快照，峰值、采样时间、订阅变化都会推给界面。
            if snap != last:
                last = snap
                events.put(snap)
        except Exception as exc:
            diag.error("reader", exc)
        stop.wait(1.0)


def _read_text(path: str) -> str:
    if not path:
        return ""
    with open(path, "r", encoding="utf-8", errors="replace") as handle:
        return handle.read()


def check(rlog: str, app: str) -> int:
    parsed = parse.parse_rlog(_read_text(rlog))
    extra = parse.parse_app(_read_text(app))
    word, _tone = parse.overall(parsed["plants"])
    print(word, extra.get("region"), extra.get("median"), "log")
    for name in parse.PLANTS:
        item = parsed["plants"][name]
        print(name, item["status"], item["peer"], item["port"], item["reason"][:80])
    return 0


def run_window() -> int:
    from winicon import apply_window_icon

    enable_dpi()
    root = tk.Tk()
    apply_window_icon(root)
    # Re-apply after the shell assigns the exe icon on first show.
    root.after(200, lambda: apply_window_icon(root))
    app = WatchApp(root)
    stop = threading.Event()
    probe = ProbeSupervisor()
    clock = ClockMonitor()
    clock.start()
    thread = threading.Thread(target=reader, args=(app._events, stop, probe, clock), daemon=True)
    thread.start()

    def shutdown() -> None:
        # 1.0 修复 G9：先等读取线程停下，再关探针，避免关完又被拉起来。
        stop.set()
        clock.stop()
        thread.join(timeout=3)
        probe.stop()

    def close() -> None:
        shutdown()
        root.destroy()

    root.protocol("WM_DELETE_WINDOW", close)
    try:
        root.mainloop()
    finally:
        shutdown()
    return 0


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if sys.stdout is None:  # 窗口版 exe 没有控制台，--version / --check 的输出直接丢弃
        sys.stdout = open(os.devnull, "w", encoding="utf-8")
    if args and args[0] == "--version":
        print(f"RithmPulse {VERSION}")
        return 0
    if args and args[0] == "--check":
        rlog = args[1] if len(args) > 1 else ""
        app = args[2] if len(args) > 2 else ""
        return check(rlog, app)
    from winproc import create_single_mutex, focus_window

    mutex = create_single_mutex(MUTEX_NAME)
    if mutex is None:
        focus_window(window_title())
        return 0
    try:
        return run_window()
    except Exception as exc:
        import traceback

        diag.error("main", exc)
        err = Path(os.environ.get("TEMP") or tempfile.gettempdir()) / "RithmPulse.err"
        try:
            err.write_text(traceback.format_exc(), encoding="utf-8")
        except OSError:
            pass
        return 1


if __name__ == "__main__":
    sys.exit(main())
