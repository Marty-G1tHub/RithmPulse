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
import nodetest
import nodewin
import parse
import reasons
import uistate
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
from version import BUNDLED, VARIANT, VERSION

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
        "latency_feed": "",
        "latency_feed_kind": "",
        "last": None,
        "sources": [],
        "latency_feed_from": "",
        "stats": None,
        "probe_state": "",
        "probe_note": "",
        "probe_detail": "",
        "probe_reason": "",
        "latency_started": "",
        "source": "",
        "when": "",
    }


def feed_text(snap: dict) -> str:
    """行情源：dxFeed / Rithmic / 未知。优先实时探针认出的连接器名，否则 app 日志 Latency manager 行。"""
    name = snap.get("latency_feed") or ""
    if not name:
        return "未知（还没有带名字的延迟记录）"
    kind = snap.get("latency_feed_kind") or ""
    label = kind if kind and kind.lower() != name.lower() else name
    text = f"{label}（{name}）" if label != name else name
    # 1.0.9：实时探针没认出名字、借用 app 日志名时标明
    if snap.get("latency_source") == "live" and snap.get("latency_feed_from") == "log":
        text += " · 名字来自 app 日志"
    return text


def source_label(src: dict) -> str:
    """单个行情源的短标签：dxFeed / Rithmic / 未知（认不出的名字一律“未知”，不显示 AX 这类码）。"""
    kind = src.get("kind") or ""
    return kind if kind in ("dxFeed", "Rithmic") else "未知"


def sources_text(snap: dict) -> str:
    """1.0.9：多个行情源并排，例如“dxFeed 108 ms · Rithmic 571 ms”。不足两个返回空串。"""
    sources = [s for s in snap.get("sources") or [] if isinstance(s.get("market"), int)]
    if snap.get("latency_source") != "live" or len(sources) < 2:
        return ""
    return " · ".join(f"{source_label(s)} {s['market']} ms" for s in sources)


def sources_detail(snap: dict) -> str:
    """详情页“各行情源”：每源一行，带完整连接器名和能读到的最后一笔 / 峰值。"""
    sources = snap.get("sources") or []
    if snap.get("latency_source") != "live" or not sources:
        return "—"
    rows = []
    for s in sources:
        bits = [f"{source_label(s)}  {s.get('market')} ms"]
        if isinstance(s.get("last"), int) and s["last"] > 0:
            bits.append(f"最后一笔 {s['last']} ms")
        if isinstance(s.get("peak"), int) and s["peak"] > 0:
            bits.append(f"峰值 {s['peak']} ms")
        name = s.get("feed") or ""
        row = " · ".join(bits)
        if name and name.lower() != source_label(s).lower():
            row += f"（{name}）"
        rows.append(row)
    return "\n".join(rows)


class WatchApp:
    ROW = 64  # 100% 缩放下的标准行高（像素），实际按 DPI 放大
    ROW_MIN = 44  # 窗口太矮时压缩到的最小行高（两行文字）
    PAGE_W = 320  # 右侧详情栏宽度（100% 缩放）

    def __init__(self, root: tk.Tk, state: dict | None = None) -> None:
        self.root = root
        # 1.0.1：像素尺寸按 DPI 放大。以前 150%/200% 缩放下字变大、行高和详情栏宽度不变，
        # 文字挤在一起、详情被截断。
        try:
            self.dpi = max(root.winfo_fpixels("1i") / 96.0, 1.0)
        except tk.TclError:
            self.dpi = 1.0
        self.row = uistate.scale(self.ROW, self.dpi)
        self.row_min = uistate.scale(self.ROW_MIN, self.dpi)
        self._row_h = self.row
        self._wheel_pending = 0
        self._pump_id = None
        self._normal_geometry = ""
        state = state or {}
        # 1.0 修复 P1：首次读盘交给读取线程，界面先用空快照立刻出来。
        self.snap = blank_snapshot()
        self.clock_offset_ms: int | None = None
        self.probe_note = ""
        # 1.0.4：节点测速窗口（按需打开）和上次测速结果
        self.nodewin = None
        self.nodetest_tools: dict | None = None  # 测试时注入假的 ping / TCP
        self.last_test = nodetest.load_last()
        self._page_drawn = None
        selected = state.get("selected")
        self.selected = selected if isinstance(selected, int) and 0 <= selected < len(parse.PLANTS) else 0
        self._page_lines: list | None = None
        self._events: queue.Queue = queue.Queue()
        self._last_size = (0, 0)
        self._list_drawn = None
        root.title(window_title())
        root.configure(bg=BG)
        self._apply_geometry(state)
        self._build()
        self._bind_input()
        self._paint()
        self._pump_id = root.after(300, self._pump)
        root.bind("<Configure>", self._on_root_configure, add="+")

    def _apply_geometry(self, state: dict) -> None:
        """1.0.1：窗口大小随 DPI 放大，并恢复上次的位置和大小（位置不在任何屏幕上时只恢复大小）。"""
        root = self.root
        screen = (root.winfo_screenwidth(), root.winfo_screenheight())
        min_w = min(uistate.scale(760, self.dpi), int(screen[0] * 0.95))
        min_h = min(uistate.scale(520, self.dpi), int(screen[1] * 0.9))
        root.minsize(min_w, min_h)
        default = f"{min(uistate.scale(960, self.dpi), screen[0])}x{min(uistate.scale(640, self.dpi), int(screen[1] * 0.92))}"
        geometry = None
        saved = state.get("geometry")
        if isinstance(saved, str):
            geometry = uistate.restore_geometry(saved, (min_w, min_h), screen, uistate.monitor_rects(screen))
        root.geometry(geometry or default)
        if state.get("zoomed") is True:
            try:
                root.state("zoomed")
            except tk.TclError:  # X11 没有 zoomed
                pass

    def window_state(self) -> dict:
        """关窗时保存：最大化/最小化时存的是还原后的大小，不是全屏或 -32000 那个位置。"""
        try:
            zoomed = self.root.state() == "zoomed"
            if self.root.state() == "normal":
                self._normal_geometry = self.root.geometry()
        except tk.TclError:
            zoomed = False
        return {"geometry": self._normal_geometry, "zoomed": zoomed, "selected": self.selected}

    def _on_root_configure(self, event) -> None:
        if event.widget is not self.root:
            return
        try:
            if self.root.state() == "normal":
                self._normal_geometry = self.root.geometry()
        except tk.TclError:
            pass

    def _build(self) -> None:
        top = tk.Frame(self.root, bg=BG)
        top.pack(fill="x", padx=28, pady=(18, 10))
        tk.Label(top, text="Rithmic", bg=BG, fg=INK, font=font_display(20)).pack(side="left")
        self.sub = tk.Label(top, text="", bg=BG, fg=MUTED, font=font_cjk(10))
        self.sub.pack(side="right", pady=(8, 0))
        # 1.0.4：节点测速按钮（Ctrl+T），按需测，不常驻
        self.test_btn = tk.Label(top, text="节点测速", bg=SELECT, fg=INK, font=font_cjk(9), padx=10, pady=3,
                                 cursor="hand2")
        self.test_btn.pack(side="right", padx=(0, 16), pady=(8, 0))
        self.test_btn.bind("<Button-1>", lambda e: self.open_nodetest())
        Hairline(self.root).pack(fill="x")

        tool = tk.Frame(self.root, bg=BG)
        tool.pack(fill="x", padx=28, pady=12)
        # 右侧是非重点：来源芯片、登陆时长。先占位，避免和左侧数字叠在一起。
        since_box = tk.Frame(tool, bg=BG)
        since_box.pack(side="right")
        tk.Label(since_box, text="登陆时长", bg=BG, fg=FAINT, font=font_cjk(9)).pack(side="left")
        # 宽 9 个字符：会话超过 100 小时（“123:45:67”）时不再被截掉最左一位
        self.since = tk.Label(since_box, text="—", bg=BG, fg=MUTED, font=font_mono(10), width=9, anchor="e")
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
        page_w = uistate.scale(self.PAGE_W, self.dpi)
        body.grid_columnconfigure(1, weight=0, minsize=page_w)
        body.grid_rowconfigure(0, weight=1)

        # 1.0.1：四个服务器是固定版面，不能滚动。以前 scrollregion 比可视区高时（窗口矮或高 DPI）
        # 滚轮会把整列往上推一行并停在那里；现在 scrollregion 始终等于可视区，且不接滚轮。
        self.list = tk.Canvas(body, bg=SURFACE, highlightthickness=0, bd=0, cursor="hand2", takefocus=0)
        self.list.grid(row=0, column=0, sticky="nsew", padx=(0, 16))
        self.list.bind("<Configure>", self._on_list_configure)
        self.list.bind("<Button-1>", self._on_click)

        page = tk.Frame(body, bg=SURFACE, width=page_w)
        self.page = page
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
            wraplength=page_w - uistate.scale(50, self.dpi),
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
            takefocus=0,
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

    def _bind_input(self) -> None:
        """滚轮和键盘统一在这里分派（1.0.1）。

        滚轮：只有指针在右侧详情栏上时才滚动详情；其他地方（包括左侧服务器列表）一律不动。
        Windows 的 Tk 8.6 可能把滚轮事件发给有焦点的控件而不是指针下的控件，所以按指针位置判断。
        详情栏自己的绑定返回 "break"，避免 Text 默认绑定再滚一遍。
        """
        root, text = self.root, self.page_body
        for target in (root, text):
            target.bind("<MouseWheel>", self._wheel)
            target.bind("<Button-4>", lambda e: self._wheel(e, delta=uistate.WHEEL_NOTCH))  # X11 上滚
            target.bind("<Button-5>", lambda e: self._wheel(e, delta=-uistate.WHEEL_NOTCH))  # X11 下滚
            target.bind("<Shift-MouseWheel>", lambda e: "break")
            target.bind("<Up>", lambda e: self._move_selection(-1))
            target.bind("<Down>", lambda e: self._move_selection(1))
            target.bind("<Prior>", lambda e: self._scroll_page(-1, "pages"))
            target.bind("<Next>", lambda e: self._scroll_page(1, "pages"))
            target.bind("<Home>", lambda e: self._scroll_to(0.0))
            target.bind("<End>", lambda e: self._scroll_to(1.0))
        for index in range(len(parse.PLANTS)):
            root.bind(str(index + 1), lambda e, i=index: self._select(i))
        # 只读文本以前点了拿不到焦点，选中文字后 Ctrl+C 没反应。
        text.bind("<Button-1>", lambda e: text.focus_set(), add="+")
        root.bind("<Control-t>", self.open_nodetest)
        root.bind("<Control-T>", self.open_nodetest)
        text.bind("<Control-a>", self._select_all)
        text.bind("<Control-A>", self._select_all)

    def _in_page(self, widget) -> bool:
        while widget is not None:
            if widget is self.page:
                return True
            widget = getattr(widget, "master", None)
        return False

    def _wheel(self, event, delta: int | None = None) -> str:
        try:
            x, y = self.root.winfo_pointerxy()
            widget = self.root.winfo_containing(x, y)
        except (tk.TclError, KeyError):
            widget = None
        if widget is None or not self._in_page(widget):
            self._wheel_pending = 0
            return "break"
        lines, self._wheel_pending = uistate.wheel_steps(
            self._wheel_pending, event.delta if delta is None else delta
        )
        if lines:
            self.page_body.yview_scroll(lines, "units")
        return "break"

    def _scroll_page(self, count: int, what: str) -> str:
        self.page_body.yview_scroll(count, what)
        return "break"

    def _scroll_to(self, fraction: float) -> str:
        self.page_body.yview_moveto(fraction)
        return "break"

    def _select_all(self, _event=None) -> str:
        self.page_body.tag_add("sel", "1.0", "end-1c")
        return "break"

    def _move_selection(self, step: int) -> str:
        self._select((self.selected + step) % len(parse.PLANTS))
        return "break"

    def _select(self, index: int) -> str:
        if index != self.selected:
            self.selected = index
            self._paint()
        return "break"

    def _on_click(self, event) -> None:
        row = int(event.y // max(self._row_h, 1))
        if 0 <= row < len(parse.PLANTS):
            self._select(row)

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
            self._pump_id = self.root.after(300, self._pump)

    def open_nodetest(self, _event=None) -> str:
        """打开节点测速窗口；已经开着就提到前面，不重复测。"""

        if self.nodewin is not None and not self.nodewin.closed:
            self.nodewin.lift()
            return "break"
        self.nodewin = nodewin.NodeTestWindow(self.root, self.nodetest_tools, on_done=self._nodetest_done, dpi=self.dpi)
        return "break"

    def _nodetest_done(self, report, rithmic=None, dxfeed=None) -> None:
        self.last_test = nodetest.merge_last(self.last_test, report, rithmic, dxfeed)
        self._paint_page()

    def cancel(self) -> None:
        if self.nodewin is not None:
            self.nodewin.close()  # 关主窗口时取消正在进行的测速
        if self._pump_id is not None:
            try:
                self.root.after_cancel(self._pump_id)
            except tk.TclError:
                pass
            self._pump_id = None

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
        kind = snap.get("latency_feed_kind") or ""
        # 1.0.7/1.0.8：延迟旁标出行情源（dxFeed / Rithmic）；名字优先实时探针，否则 app 日志
        multi = sources_text(snap)
        # 1.0.9：多个行情源时标签只写“行情延迟”，各源名字写在数字旁边
        if multi:
            self.lat_caption.configure(text="行情延迟")
        else:
            self.lat_caption.configure(text=f"{kind} 延迟" if kind in ("dxFeed", "Rithmic") else "延迟")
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
        elif multi:
            self.lat_value.configure(text=multi, fg=INK)
        else:
            # 1.0.8：有最后一笔 / 峰值时一并显示（读不到就不写）
            bits = [f"{snap['median']} ms"]
            last = snap.get("last")
            peak = snap.get("peak")
            if isinstance(last, int) and last > 0:
                bits.append(f"最后一笔 {last} ms")
            if isinstance(peak, int) and peak > 0:
                bits.append(f"峰值 {peak} ms")
            self.lat_value.configure(text=" · ".join(bits), fg=INK)
        self._tick_login()
        # 连接状态没变就不要整表重画。延迟数字每秒都在变，那是工具栏上的另一个数。
        if self._list_token() != self._list_drawn:
            self._paint_list()
        self._paint_page()
        source = snap.get("source") or ("没有 Rithmic 日志（行情源 dxFeed）" if kind == "dxFeed" else "还没有 Rithmic 日志")
        mode = "live" if src == "live" else ("log" if src == "log" else "—")
        extra = []
        note = snap.get("probe_note") or self.probe_note
        if note:
            extra.append(note)
        errors = snap.get("errors") or 0
        if errors:
            extra.append(f"后台错误 {errors} 次，见 %TEMP%\\{diag.LOG_NAME}")
        # 1.0.1：提示（权限不足、探针退出、后台错误）放最前面。以前排在最后，窗口窄时被截掉看不到。
        head = ("    ".join(extra) + "    ") if extra else ""
        build = f"v{VERSION}" + (" · 内置 .NET" if VARIANT == BUNDLED else "")
        self.foot.configure(text=f"{head}{source}    {snap.get('when', '')}    {build}    {mode}")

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
        height = max(canvas.winfo_height(), 1)
        rows = len(parse.PLANTS)
        rh = uistate.row_height(height, self.row, self.row_min, rows)
        self._row_h = rh
        pad = uistate.scale(18, self.dpi)
        plants = self.snap["plants"]
        for index, name in enumerate(parse.PLANTS):
            item = plants[name]
            y = index * rh
            bg = SELECT if index == self.selected else SURFACE
            canvas.create_rectangle(0, y, width, y + rh, fill=bg, width=0)
            canvas.create_text(pad, y + rh * 0.28, text=name, anchor="w", fill=INK, font=font_cjk(12))
            peer = item["peer"]
            port = item["port"]
            sub = f"{peer}:{port}" if peer else "—"
            canvas.create_text(pad, y + rh * 0.63, text=sub, anchor="w", fill=MUTED, font=font_mono(9))
            tone = UPDATE if item["code"] in parse.BAD else OK if item["code"] == "LoginComplete" else MUTED
            canvas.create_text(width - pad, y + rh * 0.44, text=item["status"], anchor="e", fill=tone, font=font_cjk(10))
        # 滚动区域等于可视区：confine 下画布无处可滚，左侧永远从第一行开始显示。
        canvas.configure(scrollregion=(0, 0, width, height), confine=True)
        canvas.yview_moveto(0)
        canvas.xview_moveto(0)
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
        last = self.snap.get("last")
        peak_text = f"{peak} ms" if peak is not None else "—"
        last_text = f"{last} ms" if isinstance(last, int) and last > 0 else "—"
        # 1.0.8：实时也显示探针读到的峰值；读不到仍是 —
        lines = [
            ("行情延迟", f"{lat} ms" if lat is not None else "—"),
            ("最后一笔", last_text),
            ("峰值", peak_text),
            ("采样", at),
            ("近 5 分钟（实时）", stats_text),
            ("本机时钟偏移", offset_text),
            ("订单延迟", order_text),
            ("延迟来源", "实时探针" if src == "live" else ("app 日志" if src == "log" else "—")),
            ("行情源", feed_text(self.snap)),
            ("各行情源", sources_detail(self.snap)),
            ("实时读不到的原因", self.snap.get("probe_detail") or "—"),
            ("对端", peer),
            ("连接点", item["agent"] or "—"),
            ("配置域名", "\n".join(addr_bits) if addr_bits else "—"),
            ("已订阅", subscribed),
            ("上次节点测速", nodetest.last_text(self.last_test)),
        ]
        token = (self.selected, tuple(lines))
        if token == self._page_drawn:  # 内容没变就不重建，免得打断选中文字（P9）
            return
        self._page_drawn = token
        self._render_page(lines)

    def _render_page(self, lines: list[tuple[str, str]]) -> None:
        """1.0.1：只替换变了的那几行，滚动位置和选中文字都保留。

        以前每秒延迟一变就 delete("1.0", "end") 整页重插，Text 的视图被重置到顶部，
        用户往下滚的详情立刻弹回去。现在每个值带自己的 tag（v0、v1……），原地替换。
        标签结构变了（极少见）才整页重建，这时按比例恢复原来的滚动位置。
        """
        text = self.page_body
        old = self._page_lines
        text.configure(state="normal")
        try:
            if not self.page_tag_ready:
                text.tag_configure("k", foreground=FAINT, font=font_cjk(9))
                text.tag_configure("q", foreground=MUTED, font=font_cjk(10), spacing3=8)
                self.page_tag_ready = True
            changed = page_changes(old, lines)
            if changed is None:
                first = text.yview()[0]
                text.delete("1.0", "end")
                for index, (label, value) in enumerate(lines):
                    text.insert("end", label + "\n", "k")
                    text.insert("end", value + "\n", ("q", f"v{index}"))
                text.yview_moveto(first)
            else:
                for index in changed:
                    ranges = text.tag_ranges(f"v{index}")
                    if len(ranges) < 2:
                        continue
                    start, end = str(ranges[0]), str(ranges[1])
                    text.delete(start, end)
                    text.insert(start, lines[index][1] + "\n", ("q", f"v{index}"))
        finally:
            text.configure(state="disabled")
        self._page_lines = list(lines)


def page_changes(old: list | None, new: list) -> list[int] | None:
    """详情页哪几行的值变了。标签结构不同（或首次绘制）返回 None，表示要整页重建。"""
    if old is None or len(old) != len(new) or any(a[0] != b[0] for a, b in zip(old, new, strict=True)):
        return None
    return [i for i, (a, b) in enumerate(zip(old, new, strict=True)) if a[1] != b[1]]


def reader(events: queue.Queue, stop: threading.Event, probe: ProbeSupervisor, clock: ClockMonitor) -> None:
    collector = Collector()
    last_line = reasons.LastLine()
    last = None
    last_attach = -1e9
    while not stop.is_set():
        try:
            snap = collector.poll()
            now = time.monotonic()
            # 1.0.10：不论当前是否在用实时读数，都定期确保探针在跑。
            # ATAS 退出重开后探针若已退出，不能等“不是 live”才拉起（旧 live 文件可能还在 8 秒活窗内）。
            if now - last_attach > 3.0:
                last_attach = now
                probe.ensure_running()
            # 1.0.3：底栏写明实时延迟读不到的具体原因（见 reasons.py）
            reasons.annotate(snap, probe.snapshot_status(), now, last_line)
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
    app = WatchApp(root, uistate.load_state())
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
        try:
            uistate.save_state(app.window_state())
        except Exception as exc:  # 存不了位置不影响关窗
            diag.error("ui.state", exc)
        app.cancel()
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
