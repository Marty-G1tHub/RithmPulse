"""节点测速窗口（1.0.4 起；1.0.6 统一表格样式；1.0.7 加 dxFeed；1.0.11 快速测速/原地更新进度/按网关折叠展开）。

ATAS 节点、Rithmic 网关和 dxFeed 服务器共用同一套表格：相同列、字体、行高、内边距和颜色。
模式：ATAS 节点 / Rithmic 网关 / dxFeed / 全部（ATAS → Rithmic → dxFeed，串行）。只读建议，不改 ATAS 设置。
"""
from __future__ import annotations

import copy
import queue
import threading
import tkinter as tk

import diag
import dxfeedtest
import nodetest
import rithmictest
import uistate
from theme import (
    ACCENT,
    ACCENT_SOFT,
    BG,
    CONTROL_H,
    FAINT,
    INK,
    LINE,
    MUTED,
    OK,
    PAGE_PAD,
    SURFACE,
    TOOL_GAP,
    TYPE_BODY,
    TYPE_CAPTION,
    TYPE_ROW_NAME,
    TYPE_TITLE,
    UPDATE,
    FlatButton,
    Hairline,
    font_cjk,
    font_mono,
    quiet_scrollbar,
)

# 统一表头列：ATAS / Rithmic / dxFeed 共用一套渲染
COLUMNS = ("节点", "地址", "平均 ping", "最小", "最大", "丢包", "TCP", "评分", "")
READ_ONLY = "只读建议：不会修改 ATAS 的任何设置，换节点 / 网关请在 ATAS 里自己选。"
MODES = (("atas", "ATAS 节点"), ("rithmic", "Rithmic 网关"), ("dxfeed", "dxFeed"), ("all", "全部"))
SECTIONS = ("ATAS 节点", "Rithmic 网关", "dxFeed 服务器")
BODY_FONT = TYPE_CAPTION
HEAD_FONT = TYPE_CAPTION
NOTE_FONT = TYPE_CAPTION
BEST_FONT = TYPE_ROW_NAME


def default_tools() -> dict:
    return {
        "load_config": nodetest.load_config,
        "make_pinger": nodetest.make_pinger,
        "connect": nodetest.tcp_connect_ms,
        "resolver": nodetest.resolve,
        "gap": 0.1,
        "save": nodetest.save_last,
        "gateways": None,
        "workers": rithmictest.WORKERS,
        "rithmic_full": False,  # 1.0.11：默认仅测 15 个网关服务器（~2 秒），勾选“测全部地址”才测全部 77 端点
        "dx_nodes": None,
        "tls": dxfeedtest.tls_connect_ms,
        "dx_workers": dxfeedtest.WORKERS,
        "mode": "all",
    }


class NodeTestWindow:
    POLL_MS = 100

    def __init__(self, root: tk.Misc, tools: dict | None = None, on_done=None, dpi: float = 1.0) -> None:
        self.tools = {**default_tools(), **(tools or {})}
        self.on_done = on_done
        self.dpi = dpi
        self.win = tk.Toplevel(root)
        self.win.title("节点测速 · RithmPulse")
        self.win.configure(bg=BG)
        self.win.geometry(f"{uistate.scale(900, dpi)}x{uistate.scale(640, dpi)}")
        self.win.minsize(uistate.scale(640, dpi), uistate.scale(420, dpi))
        self.win.protocol("WM_DELETE_WINDOW", self.close)
        self.win.bind("<Escape>", lambda e: self.close())
        self.win.bind("<F5>", lambda e: self.start())
        self.events: queue.Queue = queue.Queue()
        self.cancel_event = threading.Event()
        self.thread: threading.Thread | None = None
        self.poll_id = None
        self.closed = False
        self.config: nodetest.Config | None = None
        self.rows: list = []
        self.stages: list[str] = []
        self.report: nodetest.Report | None = None
        self.rreport: rithmictest.RithmicReport | None = None
        self.rprogress = ""
        self.dreport: dxfeedtest.DxReport | None = None
        self.dprogress = ""
        self.running_mode = ""
        self.mode = tk.StringVar(self.win, value=self.tools.get("mode") or "all")
        self.rping = tk.BooleanVar(self.win, value=False)
        self.rfull = tk.BooleanVar(self.win, value=bool(self.tools.get("rithmic_full", False)))
        self.show_all = tk.BooleanVar(self.win, value=False)
        self._expanded: set[str] = set()
        self._rprogress_lbl: tk.Label | None = None
        self._dprogress_lbl: tk.Label | None = None
        self._wheel_pending = 0
        self._build()
        self.start()

    def _build(self) -> None:
        win = self.win
        head = tk.Frame(win, bg=BG)
        head.pack(fill="x", padx=PAGE_PAD, pady=(16, 6))
        tk.Label(head, text="节点测速", bg=BG, fg=INK, font=font_cjk(TYPE_TITLE, "bold")).pack(side="left")
        self.status = tk.Label(head, text="", bg=BG, fg=MUTED, font=font_cjk(TYPE_BODY))
        self.status.pack(side="right", pady=(TOOL_GAP // 2, 0))
        opts = tk.Frame(win, bg=BG, height=uistate.scale(CONTROL_H, self.dpi))
        opts.pack(fill="x", padx=PAGE_PAD, pady=(0, 4))
        opts.pack_propagate(False)
        self.mode_buttons = []
        for value, label in MODES:
            b = tk.Radiobutton(opts, text=label, value=value, variable=self.mode, command=self._mode_changed,
                               bg=BG, fg=INK, selectcolor=SURFACE, activebackground=BG, font=font_cjk(TYPE_BODY),
                               highlightthickness=0, cursor="hand2", activeforeground=INK)
            b.pack(side="left", padx=(0, 10), fill="y")
            self.mode_buttons.append(b)
        self.rping_box = tk.Checkbutton(opts, text="Rithmic 也 ping", variable=self.rping, bg=BG, fg=MUTED,
                                        selectcolor=SURFACE, activebackground=BG, activeforeground=MUTED, font=font_cjk(NOTE_FONT),
                                        highlightthickness=0)
        self.rping_box.pack(side="left", padx=(14, 0), fill="y")
        self.rfull_box = tk.Checkbutton(opts, text="测全部地址", variable=self.rfull, bg=BG, fg=MUTED,
                                        selectcolor=SURFACE, activebackground=BG, activeforeground=MUTED, font=font_cjk(NOTE_FONT),
                                        highlightthickness=0)
        self.rfull_box.pack(side="left", padx=(8, 0), fill="y")
        self.show_all_box = tk.Checkbutton(opts, text="显示每个地址", variable=self.show_all,
                                           command=self._paint_table, bg=BG, fg=MUTED, selectcolor=SURFACE,
                                           activebackground=BG, font=font_cjk(NOTE_FONT), highlightthickness=0)
        self.show_all_box.pack(side="left", padx=(8, 0), fill="y")
        self.params = tk.Label(win, text="", bg=BG, fg=FAINT, font=font_cjk(NOTE_FONT), anchor="w", justify="left",
                               wraplength=uistate.scale(900 - PAGE_PAD * 2, self.dpi))
        self.params.pack(fill="x", padx=PAGE_PAD)
        Hairline(win).pack(fill="x", padx=PAGE_PAD, pady=(8, 0))

        foot = tk.Frame(win, bg=BG)
        foot.pack(side="bottom", fill="x", padx=PAGE_PAD, pady=(6, 14))
        control_h = uistate.scale(CONTROL_H, self.dpi)
        self.close_btn = FlatButton(foot, "关闭", command=self.close, fixed_h=control_h)
        self.close_btn.pack(side="right")
        # 一屏只有一个实心 accent 按钮：重新测速是本窗主操作
        self.rerun = FlatButton(foot, "重新测速", command=self.start, accent=True, fixed_h=control_h)
        self.rerun.pack(side="right", padx=(0, TOOL_GAP))
        tk.Label(foot, text=READ_ONLY, bg=BG, fg=FAINT, font=font_cjk(TYPE_CAPTION),
                 anchor="w", justify="left").pack(side="left", pady=(TOOL_GAP, 0))

        wrap = uistate.scale(840, self.dpi)
        self.summary = tk.Frame(win, bg=BG)
        self.summary.pack(side="bottom", fill="x", padx=PAGE_PAD, pady=(4, 0))
        self.best = tk.Label(self.summary, text="", bg=BG, fg=ACCENT, font=font_cjk(BEST_FONT), anchor="w",
                             justify="left", wraplength=wrap)
        self.best.pack(fill="x")
        self.reason = tk.Label(self.summary, text="", bg=BG, fg=MUTED, font=font_cjk(NOTE_FONT), anchor="w",
                               justify="left", wraplength=wrap)
        self.reason.pack(fill="x")
        self.notes = tk.Label(self.summary, text="", bg=BG, fg=UPDATE, font=font_cjk(NOTE_FONT), anchor="w",
                              justify="left", wraplength=wrap)
        self.notes.pack(fill="x", pady=(4, 0))

        # 结果区：可滚动的共用表格（ATAS / Rithmic / dxFeed 同一套单元格）
        self.scroll = tk.Frame(win, bg=SURFACE, highlightthickness=1, highlightbackground=LINE,
                               highlightcolor=LINE)
        self.scroll.pack(fill="both", expand=True, padx=PAGE_PAD, pady=(10, 6))
        self.vbar = quiet_scrollbar(self.scroll)
        self.vbar.pack(side="right", fill="y")
        self.canvas = tk.Canvas(self.scroll, bg=SURFACE, highlightthickness=0, bd=0,
                                yscrollcommand=self.vbar.set)
        self.canvas.pack(side="left", fill="both", expand=True)
        self.vbar.configure(command=self.canvas.yview)
        self.table = tk.Frame(self.canvas, bg=SURFACE)
        self._table_id = self.canvas.create_window((0, 0), window=self.table, anchor="nw")
        self.table.bind("<Configure>", self._sync_scroll)
        self.canvas.bind("<Configure>", self._sync_scroll)
        for w in (self.canvas, self.table, self.scroll):
            w.bind("<MouseWheel>", self._on_wheel)
            w.bind("<Button-4>", self._on_wheel)
            w.bind("<Button-5>", self._on_wheel)

        # 兼容旧测试：rframe 指向滚动区；Rithmic 不再用独立 Text
        self.rframe = self.scroll
        self.rtext = None

    def _sync_scroll(self, _event=None) -> None:
        if self.closed:
            return
        self.canvas.configure(scrollregion=self.canvas.bbox("all"))
        width = self.canvas.winfo_width()
        if width > 1:
            self.canvas.itemconfigure(self._table_id, width=width)

    def _on_wheel(self, event) -> str:
        if self.closed:
            return "break"
        if getattr(event, "num", None) == 4:
            delta = 120
        elif getattr(event, "num", None) == 5:
            delta = -120
        else:
            delta = int(getattr(event, "delta", 0) or 0)
        steps, self._wheel_pending = uistate.wheel_steps(self._wheel_pending, delta)
        if steps:
            self.canvas.yview_scroll(steps, "units")
        return "break"

    def _layout(self) -> None:
        """1.0.6 起只有一张表，模式只影响画什么，不再拆两个可视区域。"""
        if self.closed:
            return

    def _mode_changed(self) -> None:
        if self.closed:
            return
        if not (self.thread and self.thread.is_alive()):
            self._paint_table()

    def _toggle_gateway(self, name: str) -> None:
        if self.closed:
            return
        if name in self._expanded:
            self._expanded.discard(name)
        else:
            self._expanded.add(name)
        self._paint_table()

    def _cell(self, row: int, col: int, text: str, fg: str, bg: str, mono: bool = False,
              span: int = 1, anchor: str | None = None, wrap: int = 0, on_click=None) -> tk.Label:
        if anchor is None:
            anchor = "e" if 2 <= col <= 7 else "w"
        kw: dict = {}
        if wrap:
            kw["wraplength"] = wrap
            if anchor == "w":
                kw["justify"] = "left"
        if on_click is not None:
            kw["cursor"] = "hand2"
        lbl = tk.Label(self.table, text=text, bg=bg, fg=fg,
                       font=font_mono(BODY_FONT) if mono else font_cjk(BODY_FONT),
                       anchor=anchor, padx=8, pady=3, **kw)
        lbl.grid(row=row, column=col, columnspan=span, sticky="ew")
        if on_click is not None:
            lbl.bind("<Button-1>", lambda _e, fn=on_click: fn())
        return lbl

    def _header_row(self, row: int, tcp_label: str = "TCP") -> int:
        for col, name in enumerate(COLUMNS):
            self._cell(row, col, tcp_label if name == "TCP" else name, FAINT, SURFACE)
            self.table.grid_columnconfigure(col, weight=1 if col == len(COLUMNS) - 1 else 0)
        return row + 1

    def _section_row(self, row: int, title: str) -> int:
        self._cell(row, 0, title, FAINT, SURFACE, span=len(COLUMNS), anchor="w")
        return row + 1

    # ------------------------------------------------------------ 行数据 → 单元格
    @staticmethod
    def _addr(host: str, ip: str | None, port: int | None = None) -> str:
        base = f"{host}:{port}" if port is not None else host
        if not ip or ip == host:
            return base
        return f"{base} → {ip}"

    @staticmethod
    def _tcp_text(r: nodetest.NodeResult | None, use_median: bool = False) -> str:
        if r is None:
            return "—"
        if r.tcp:
            val = r.tcp_med if use_median else r.tcp_avg
            return f"{val:g} ms"
        if r.tcp_sent:
            return r.tcp_error or "失败"
        return "—"

    @staticmethod
    def _ping_cells(r: nodetest.NodeResult | None) -> tuple[str, str, str, str]:
        if r is None or not r.ping_sent:
            return "—", "—", "—", "—"
        return (nodetest.fmt_ms(r.avg_ping), nodetest.fmt_ms(r.min_ping), nodetest.fmt_ms(r.max_ping),
                nodetest.fmt_pct(r.loss))

    def _paint_atas_row(self, row: int, r: nodetest.NodeResult, stage: str = "",
                        best: nodetest.NodeResult | None = None, done: bool = False) -> int:
        is_best = done and r is best
        bg = ACCENT_SOFT if is_best else SURFACE
        fg = ACCENT if is_best else INK
        if done:
            bits = []
            if is_best:
                bits.append("推荐")
            elif r.error:
                bits.append(r.error)
            elif not r.tcp and r.tcp_sent:
                bits.append("TCP 连不上")
            if r.ping_jitter is not None and r.ping_jitter >= 1:
                bits.append(f"波动 {r.ping_jitter:g} ms")
            tail = " · ".join(bits)
        else:
            tail = stage
        if done and r.proxy:
            tail = (tail + " " if tail else "") + "⚠ 可能被代理"
        avg, mn, mx, loss = self._ping_cells(r)
        values = [
            r.name, self._addr(r.host, r.ip),
            avg, mn, mx, loss,
            self._tcp_text(r),
            nodetest.fmt_score(r) if done else "",
            tail,
        ]
        addr_wrap = uistate.scale(260, self.dpi)
        note_wrap = uistate.scale(220, self.dpi)
        for col, value in enumerate(values):
            color = fg
            if col == 8 and not is_best:
                color = UPDATE if done and (r.error or (not r.tcp and r.tcp_sent)) else MUTED
            if col == 8 and done and r.proxy:
                color = UPDATE
            wrap = addr_wrap if col == 1 else (note_wrap if col == 8 else 0)
            self._cell(row, col, value, color, bg, mono=2 <= col <= 7, wrap=wrap)
        return row + 1

    def _paint_gateway_row(self, row: int, g: rithmictest.GatewayResult,
                           best: rithmictest.GatewayResult | None, brokers_only: bool) -> int:
        b = g.broker
        is_best = g is best
        bg = ACCENT_SOFT if is_best else SURFACE
        fg = ACCENT if is_best else INK
        if b is None:
            addr, ping, tcp, loss = "没有网关服务器地址", ("—", "—", "—", "—"), "—", "—"
        else:
            addr = f"{b.host}:{b.port}"
            if b.ping_sent:
                ping = self._ping_cells(b)
                loss = ping[3]
            else:
                ping = ("—", "—", "—", "—")
                loss = nodetest.fmt_pct(b.tcp_fail) if b.tcp_sent else "—"
                if b.tcp_sent and b.tcp_fail:
                    loss = f"失败 {loss}"
                elif b.tcp_sent:
                    loss = "0%"
            tcp = self._tcp_text(b, use_median=True)
            if b.error and not b.tcp_sent:
                tcp = "DNS 失败" if "DNS" in (b.error or "") else "—"
                loss = "—"
        tail_parts = []
        if is_best:
            tail_parts.append("推荐")
        if g.feed_mode:
            tail_parts.append(g.feed_mode)
        if brokers_only:
            if b is not None and b.tcp_jitter is not None and b.tcp_jitter >= 1:
                tail_parts.append(f"波动 {b.tcp_jitter:g} ms")
        else:
            tail_parts.append(f"可达 {g.reachable}/{g.total}")
            if g.fastest is not None:
                tail_parts.append(f"最快 {nodetest.fmt_ms(g.fastest)}")
            if b is not None and b.tcp_jitter is not None and b.tcp_jitter >= 1:
                tail_parts.append(f"波动 {b.tcp_jitter:g} ms")
        if g.proxy:
            tail_parts.append("⚠ 可能被代理")
        elif g.score >= rithmictest.UNUSABLE and not is_best:
            if b is not None and b.error:
                tail_parts.append(b.error)
            elif b is not None and b.tcp_sent and not b.tcp:
                tail_parts.append("TCP 连不上")
        tail = " · ".join(tail_parts)
        values = [
            g.name, addr,
            ping[0], ping[1], ping[2], loss, tcp,
            rithmictest.fmt_score(g),
            tail,
        ]
        addr_wrap = uistate.scale(260, self.dpi)
        note_wrap = uistate.scale(220, self.dpi)
        toggle = lambda name=g.name: self._toggle_gateway(name)
        for col, value in enumerate(values):
            color = fg
            if col == 8 and not is_best:
                color = UPDATE if ("⚠" in value or "连不上" in value or "DNS" in value) else MUTED
            if col == 8 and g.proxy:
                color = UPDATE
            wrap = addr_wrap if col == 1 else (note_wrap if col == 8 else 0)
            self._cell(row, col, value, color, bg, mono=2 <= col <= 7, wrap=wrap, on_click=toggle)
        return row + 1

    def _paint_endpoint_row(self, row: int, e: rithmictest.Endpoint, r: nodetest.NodeResult) -> int:
        roles = "/".join(rithmictest.ROLE_NAMES.get(x, x) for x in e.roles)
        name = f"  {roles}"
        addr = self._addr(e.host, r.ip, e.port)
        if r.ping_sent:
            ping = self._ping_cells(r)
            loss = ping[3]
        else:
            ping = ("—", "—", "—", "—")
            if r.error:
                loss = "—"
            elif r.tcp_sent:
                loss = f"失败 {nodetest.fmt_pct(r.tcp_fail)}" if r.tcp_fail else "0%"
            else:
                loss = "—"
        tcp = self._tcp_text(r, use_median=True)
        if r.error:
            tcp = r.error if not r.tcp_sent else tcp
        tail = ""
        if r.proxy:
            tail = f"⚠ {r.proxy}"
        elif r.error:
            tail = r.error
        elif r.tcp_sent and not r.tcp:
            tail = r.tcp_error or "TCP 连不上"
        elif not r.tcp_sent:
            tail = "快速模式未测"
        bad = bool(r.error or (r.tcp_sent and not r.tcp) or r.proxy)
        fg = UPDATE if bad else MUTED
        values = [name, addr, ping[0], ping[1], ping[2], loss, tcp, "", tail]
        addr_wrap = uistate.scale(260, self.dpi)
        note_wrap = uistate.scale(220, self.dpi)
        for col, value in enumerate(values):
            wrap = addr_wrap if col == 1 else (note_wrap if col == 8 else 0)
            self._cell(row, col, value, fg if col in (0, 1, 8) else MUTED, SURFACE,
                       mono=2 <= col <= 7, wrap=wrap)
        return row + 1

    def _paint_dx_row(self, row: int, r: dxfeedtest.DxResult, best: dxfeedtest.DxResult | None) -> int:
        is_best = r is best
        bg = ACCENT_SOFT if is_best else SURFACE
        fg = ACCENT if is_best else INK
        values = dxfeedtest.row_cells(r, best, self.show_all.get() if self.show_all is not None else False)
        bad = bool(r.proxy or r.error or r.score >= dxfeedtest.NO_TLS)
        addr_wrap = uistate.scale(260, self.dpi)
        note_wrap = uistate.scale(220, self.dpi)
        for col, value in enumerate(values):
            color = fg
            if col == 8 and not is_best:
                color = UPDATE if bad else MUTED
            elif r.node.kind != "market" and not is_best and col != 8:
                color = MUTED
            wrap = addr_wrap if col == 1 else (note_wrap if col == 8 else 0)
            self._cell(row, col, value, color, bg, mono=2 <= col <= 7, wrap=wrap)
        return row + 1

    def _paint_table(self) -> None:
        if self.closed:
            return
        self._rprogress_lbl = None
        self._dprogress_lbl = None
        for child in self.table.winfo_children():
            child.destroy()
        mode = self.running_mode or (self.mode.get() if self.mode is not None else "all")
        row = 0
        show_atas = mode in ("atas", "all")
        show_rith = mode in ("rithmic", "all")
        show_dx = mode in ("dxfeed", "all")

        if show_atas:
            if mode == "all":
                row = self._section_row(row, "ATAS 节点")
            cfg = self.config
            ports = {n.port for n in cfg.nodes} if cfg else {nodetest.PORT}
            tcp_head = f"TCP {ports.pop()}" if len(ports) == 1 else "TCP"
            row = self._header_row(row, tcp_head)
            best = self.report.best if self.report else None
            done = self.report is not None
            if self.rows:
                for i, r in enumerate(self.rows):
                    stage = self.stages[i] if i < len(self.stages) else ""
                    row = self._paint_atas_row(row, r, stage, best, done)
            elif done:
                row = self._section_row(row, "（无 ATAS 结果）")

        if show_rith:
            if mode == "all":
                row = self._section_row(row, "Rithmic 网关")
            row = self._header_row(row, "TCP")
            if self.rreport is None:
                self._rprogress_lbl = self._cell(row, 0, self.rprogress or "等待…", MUTED, SURFACE, span=len(COLUMNS))
                row += 1
            else:
                best = self.rreport.best
                show_all = bool(self.show_all is not None and self.show_all.get())
                for g in self.rreport.gateways:
                    row = self._paint_gateway_row(row, g, best, self.rreport.brokers_only)
                    if show_all or g.name in self._expanded:
                        eps = [(e, r) for e, r in g.endpoints if (not self.rreport.brokers_only or r.tcp_sent or r.error)]
                        for e, r in eps:
                            row = self._paint_endpoint_row(row, e, r)

        if show_dx:
            if mode == "all":
                row = self._section_row(row, "dxFeed 服务器")
            row = self._header_row(row, "TCP/TLS")
            if self.dreport is None:
                self._dprogress_lbl = self._cell(row, 0, self.dprogress or "等待…", MUTED, SURFACE, span=len(COLUMNS))
                row += 1
            else:
                best = self.dreport.best
                for r in self.dreport.results:
                    row = self._paint_dx_row(row, r, best)
        self.win.update_idletasks()
        self._sync_scroll()

    # ------------------------------------------------------------ 运行
    def start(self) -> None:
        if self.closed or (self.thread and self.thread.is_alive()):
            return
        mode = self.mode.get()
        self.running_mode = mode
        self._expanded.clear()
        self._layout()
        try:
            self.config = self.tools["load_config"]()
        except Exception as exc:
            diag.error("nodetest.config", exc)
            self.config = nodetest.Config(list(nodetest.DEFAULT_NODES))
        cfg = self.config
        rfull = bool(self.rfull.get())
        parts = []
        if mode in ("atas", "all"):
            parts.append(f"ATAS 节点：ping {cfg.ping_count} 次 · TCP {cfg.tcp_count} 次 · 超时 {cfg.timeout_ms} ms")
        if mode in ("rithmic", "all"):
            ping = f" · ping {rithmictest.PING_COUNT} 次" if self.rping.get() else ""
            scope = "全部地址" if rfull else "仅网关服务器"
            parts.append(f"Rithmic 网关（{scope}）：TCP {rithmictest.TCP_COUNT} 次{ping} · "
                         f"最多 {self.tools['workers']} 个并发")
        if mode in ("dxfeed", "all"):
            parts.append(f"dxFeed：HTTPS 测 TCP+TLS 握手 {dxfeedtest.TLS_COUNT} 次、6450 测 TCP {dxfeedtest.TCP_COUNT} 次 · "
                         f"超时 {dxfeedtest.TLS_TIMEOUT_MS // 1000} s")
        self.params.configure(text="　｜　".join(parts) + " · 评分越低越好")
        self.rows = [nodetest.NodeResult(n.name, n.host, n.port) for n in cfg.nodes] if mode in ("atas", "all") else []
        self.stages = ["等待"] * len(self.rows)
        self.report = None
        self.rreport = None
        self.rprogress = "等 ATAS 节点测完…" if mode == "all" else "等待…"
        self.dreport = None
        self.dprogress = "等 Rithmic 网关测完…" if mode == "all" else "等待…"
        self.best.configure(text="")
        self.reason.configure(text="")
        self.notes.configure(text=cfg.warning)
        self.status.configure(text="测速中…", fg=MUTED)
        self.rerun.configure(state="disabled")
        for b in (*self.mode_buttons, self.rping_box, self.rfull_box):
            b.configure(state="disabled")
        self._paint_table()
        self.cancel_event = threading.Event()
        self.events = queue.Queue()
        args = (dict(self.tools), cfg, mode, self.rping.get(), not rfull, self.cancel_event, self.events)
        self.thread = threading.Thread(target=NodeTestWindow._work, args=args, daemon=True)
        self.thread.start()
        if self.poll_id is None:
            self.poll_id = self.win.after(self.POLL_MS, self._poll)

    @staticmethod
    def _work(tools: dict, cfg, mode: str, rping: bool, brokers_only: bool,
              cancel: threading.Event, events: queue.Queue) -> None:
        try:
            if mode in ("atas", "all"):
                pinger = None
                try:
                    pinger = tools["make_pinger"]()

                    def progress(index, result, stage):
                        events.put(("progress", index, copy.deepcopy(result), stage))

                    report = nodetest.run(cfg, progress, cancel, pinger, tools["connect"], tools["resolver"],
                                          gap=tools["gap"])
                finally:
                    if pinger is not None and hasattr(pinger, "close"):
                        pinger.close()
                events.put(("atas", report))
            if mode in ("rithmic", "all") and not cancel.is_set():
                def rprogress(done, total, text):
                    events.put(("rprogress", done, total, text))

                rreport = rithmictest.run(
                    tools["gateways"], rprogress, cancel, tools["connect"], tools["resolver"],
                    tools["make_pinger"] if rping else None, workers=tools["workers"],
                    brokers_only=brokers_only,
                )
                events.put(("rithmic", rreport))
            if mode in ("dxfeed", "all") and not cancel.is_set():
                def dprogress(done, total, text):
                    events.put(("dprogress", done, total, text))

                dreport = dxfeedtest.run(
                    tools.get("dx_nodes"), dprogress, cancel, tools["resolver"], tools["connect"],
                    tools["tls"], workers=tools["dx_workers"],
                )
                events.put(("dxfeed", dreport))
            events.put(("done",))
        except Exception as exc:
            diag.error("nodetest.run", exc)
            events.put(("failed", str(exc)))

    def _poll(self) -> None:
        self.poll_id = None
        if self.closed:
            return
        rebuild = False
        try:
            while True:
                event = self.events.get_nowait()
                kind = event[0]
                if kind == "progress":
                    rebuild = True
                    _, index, result, stage = event
                    if index < len(self.rows):
                        self.rows[index] = result
                        self.stages[index] = stage
                        done = sum(1 for s in self.stages if s in ("完成", "失败"))
                        self.status.configure(text=f"测速中… {result.name} {stage}（{done}/{len(self.rows)}）")
                elif kind == "atas":
                    rebuild = True
                    self._show_atas(event[1])
                elif kind == "rprogress":
                    _, done, total, text = event
                    self.rprogress = f"Rithmic 测速中… {done}/{total}  {text}"
                    self.status.configure(text=f"Rithmic 测速中…（{done}/{total}）")
                    # 1.0.11：原地更新进度文字，不再每 100ms 销毁重建整张表格
                    if self._rprogress_lbl is not None and self._rprogress_lbl.winfo_exists():
                        self._rprogress_lbl.configure(text=self.rprogress)
                    else:
                        rebuild = True
                elif kind == "rithmic":
                    rebuild = True
                    self.rreport = event[1]
                elif kind == "dprogress":
                    _, done, total, text = event
                    self.dprogress = f"dxFeed 测速中… {done}/{total}  {text}"
                    self.status.configure(text=f"dxFeed 测速中…（{done}/{total}）")
                    if self._dprogress_lbl is not None and self._dprogress_lbl.winfo_exists():
                        self._dprogress_lbl.configure(text=self.dprogress)
                    else:
                        rebuild = True
                elif kind == "dxfeed":
                    rebuild = True
                    self.dreport = event[1]
                elif kind == "done":
                    rebuild = True
                    self._finish()
                else:
                    self.status.configure(text=f"测速出错：{event[1]}", fg=UPDATE)
                    self._unlock()
        except queue.Empty:
            pass
        if rebuild and not self.closed:
            self._paint_table()
            self._paint_summary()
        running = self.thread is not None and self.thread.is_alive()
        if not self.closed and (running or not self.events.empty()):
            self.poll_id = self.win.after(self.POLL_MS, self._poll)

    def _show_atas(self, report: nodetest.Report) -> None:
        self.report = report
        self.rows = list(report.results)

    def _paint_summary(self) -> None:
        best_lines, reasons, notes = [], [], []
        report, rrep = self.report, self.rreport
        if report is not None:
            b = report.best
            best_lines.append(f"推荐节点：{b.name}（{b.host}）" if b else "没有可用的 ATAS 节点。请检查网络、代理或防火墙。")
            if b:
                reasons.append(f"原因：{report.reason()}")
            notes += report.notes()
        if rrep is not None:
            g = rrep.best
            if g:
                br = g.broker
                best_lines.append(f"推荐 Rithmic 网关：{g.name}（{br.host}:{br.port}）")
                reasons.append(f"Rithmic：{rrep.reason()}")
            else:
                best_lines.append("没有可用的 Rithmic 网关。请检查网络、代理或防火墙。")
            notes += rrep.notes()
        drep = self.dreport
        if drep is not None:
            d = drep.best
            if d:
                best_lines.append(f"推荐 dxFeed 行情口：{d.name}（{d.host}:{d.port}）")
                reasons.append(f"dxFeed：{drep.reason()}")
            else:
                best_lines.append("没有可用的 dxFeed 行情口。请检查网络、代理或防火墙。")
            notes += drep.notes()
        ok = self._all_ok()
        self.best.configure(text="\n".join(best_lines), fg=ACCENT if ok else UPDATE)
        self.reason.configure(text="\n".join(reasons))
        if report is not None or rrep is not None or drep is not None:
            self.notes.configure(text="\n".join(notes))

    def _unlock(self) -> None:
        self.rerun.configure(state="normal")
        for b in (*self.mode_buttons, self.rping_box, self.rfull_box):
            b.configure(state="normal")
        self.running_mode = ""

    def _all_ok(self) -> bool:
        return all(rep is None or rep.best is not None for rep in (self.report, self.rreport, self.dreport))

    def _finish(self) -> None:
        report, rrep, drep = self.report, self.rreport, self.dreport
        parts = [x for x in (report, rrep, drep) if x is not None]
        cancelled = any(x.cancelled for x in parts)
        when = parts[-1].when if parts else ""
        self.status.configure(text="已取消" if cancelled else f"完成 · {when[11:]}", fg=OK if self._all_ok() else UPDATE)
        self._unlock()
        if not parts:
            return
        try:
            self.tools["save"](report, rrep, drep)
        except Exception as exc:
            diag.error("nodetest.save", exc)
        if self.on_done:
            self.on_done(report, rrep, drep)

    def close(self) -> None:
        if self.closed:
            return
        self.closed = True
        self.cancel_event.set()
        if self.poll_id is not None:
            try:
                self.win.after_cancel(self.poll_id)
            except tk.TclError:
                pass
            self.poll_id = None
        try:
            self.win.destroy()
        except tk.TclError:
            pass
        self.mode = self.rping = self.rfull = self.show_all = None

    def lift(self) -> None:
        try:
            self.win.deiconify()
            self.win.lift()
            self.win.focus_force()
        except tk.TclError:
            pass

    def table_text(self) -> list[list[str]]:
        """表格当前显示的文字（测试用）。含分区标题行（只有第 0 列有字）。"""
        grid: dict[tuple[int, int], str] = {}
        for child in self.table.winfo_children():
            info = child.grid_info()
            r, c = int(info["row"]), int(info["column"])
            grid[(r, c)] = child.cget("text")
        rows = max((r for r, _ in grid), default=-1) + 1
        out = []
        for r in range(rows):
            line = [""] * len(COLUMNS)
            for c in range(len(COLUMNS)):
                if (r, c) in grid:
                    line[c] = grid[(r, c)]
            out.append(line)
        return out

    def rithmic_text(self) -> str:
        """兼容测试：把 Rithmic 相关行拼成可读文本。"""
        rows = self.table_text()
        lines = []
        in_rith = False
        mode = self.running_mode or (self.mode.get() if self.mode is not None else "")
        if mode == "rithmic":
            in_rith = True
        for row in rows:
            name = row[0]
            if name == "Rithmic 网关":
                in_rith = True
                continue
            if name in ("ATAS 节点", "dxFeed 服务器"):
                in_rith = False
                continue
            if name in COLUMNS or name == "TCP" or name.startswith("TCP "):
                continue
            if not in_rith:
                continue
            if not name and not any(row):
                continue
            if name == "节点":
                continue
            addr, score, tcp, note = row[1], row[7], row[6], row[8]
            if name.startswith("  "):
                lines.append(f"{name.strip()} {addr}  {tcp}{('  ' + note) if note else ''}".rstrip())
            else:
                mark = "★ " if "推荐" in note else "  "
                bits = [f"{mark}{name}", f"评分 {score}" if score else "", addr, f"TCP {tcp}" if tcp and tcp != "—" else tcp]
                if note:
                    bits.append(note)
                lines.append("  ".join(x for x in bits if x))
        return "\n".join(lines) + ("\n" if lines else "")
