"""节点测速窗口（1.0.4 起；1.0.5 加 Rithmic 网关）。测量在后台线程里跑，界面不卡；关窗即取消。

模式：ATAS 节点 / Rithmic 网关 / 全部（先 ATAS 后 Rithmic，串行，互不干扰）。只读建议，不改 ATAS 设置。
"""
from __future__ import annotations

import copy
import queue
import threading
import tkinter as tk

import diag
import nodetest
import rithmictest
import uistate
from theme import ACCENT, ACCENT_SOFT, BG, FAINT, INK, MUTED, OK, SELECT, SURFACE, UPDATE, Hairline, font_cjk, font_mono

COLUMNS = ("节点", "IP", "平均 ping", "最小", "最大", "丢包", "TCP", "评分", "")
READ_ONLY = "只读建议：不会修改 ATAS 的任何设置，换节点 / 网关请在 ATAS 里自己选。"
MODES = (("atas", "ATAS 节点"), ("rithmic", "Rithmic 网关"), ("all", "全部"))


def default_tools() -> dict:
    return {
        "load_config": nodetest.load_config,
        "make_pinger": nodetest.make_pinger,
        "connect": nodetest.tcp_connect_ms,
        "resolver": nodetest.resolve,
        "gap": 0.1,
        "save": nodetest.save_last,
        "gateways": None,  # None = 内置的 Rithmic 网关列表
        "workers": rithmictest.WORKERS,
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
        self.win.minsize(uistate.scale(600, dpi), uistate.scale(420, dpi))
        self.win.protocol("WM_DELETE_WINDOW", self.close)
        self.win.bind("<Escape>", lambda e: self.close())
        self.win.bind("<F5>", lambda e: self.start())
        self.events: queue.Queue = queue.Queue()
        self.cancel_event = threading.Event()
        self.thread: threading.Thread | None = None
        self.poll_id = None
        self.closed = False
        self.config: nodetest.Config | None = None
        self.rows: list = []  # 当前显示的 NodeResult（测试中按节点顺序，完成后按评分）
        self.stages: list[str] = []
        self.report: nodetest.Report | None = None
        self.rreport: rithmictest.RithmicReport | None = None
        self.rprogress = ""
        self.running_mode = ""
        self.mode = tk.StringVar(self.win, value=self.tools.get("mode") or "all")
        self.rping = tk.BooleanVar(self.win, value=False)
        self.show_all = tk.BooleanVar(self.win, value=False)
        self._build()
        self.start()

    # ------------------------------------------------------------ 界面
    def _build(self) -> None:
        win = self.win
        head = tk.Frame(win, bg=BG)
        head.pack(fill="x", padx=24, pady=(16, 6))
        tk.Label(head, text="节点测速", bg=BG, fg=INK, font=font_cjk(14)).pack(side="left")
        self.status = tk.Label(head, text="", bg=BG, fg=MUTED, font=font_cjk(10))
        self.status.pack(side="right")
        opts = tk.Frame(win, bg=BG)
        opts.pack(fill="x", padx=24, pady=(0, 4))
        self.mode_buttons = []
        for value, label in MODES:
            b = tk.Radiobutton(opts, text=label, value=value, variable=self.mode, command=self._mode_changed,
                               bg=BG, fg=INK, selectcolor=SURFACE, activebackground=BG, font=font_cjk(10),
                               highlightthickness=0, cursor="hand2")
            b.pack(side="left", padx=(0, 10))
            self.mode_buttons.append(b)
        self.rping_box = tk.Checkbutton(opts, text="Rithmic 也 ping", variable=self.rping, bg=BG, fg=MUTED,
                                        selectcolor=SURFACE, activebackground=BG, font=font_cjk(9), highlightthickness=0)
        self.rping_box.pack(side="left", padx=(14, 0))
        self.show_all_box = tk.Checkbutton(opts, text="显示每个地址", variable=self.show_all, command=self._paint_rithmic,
                                           bg=BG, fg=MUTED, selectcolor=SURFACE, activebackground=BG, font=font_cjk(9),
                                           highlightthickness=0)
        self.show_all_box.pack(side="left", padx=(8, 0))
        self.params = tk.Label(win, text="", bg=BG, fg=FAINT, font=font_cjk(9), anchor="w", justify="left")
        self.params.pack(fill="x", padx=24)
        Hairline(win).pack(fill="x", pady=(8, 0))

        foot = tk.Frame(win, bg=BG)
        foot.pack(side="bottom", fill="x", padx=24, pady=(6, 14))
        self.close_btn = tk.Button(foot, text="关闭", command=self.close, relief="flat", bg=SELECT, fg=INK,
                                   font=font_cjk(10), padx=14, cursor="hand2")
        self.close_btn.pack(side="right")
        self.rerun = tk.Button(foot, text="重新测速", command=self.start, relief="flat", bg=ACCENT_SOFT, fg=ACCENT,
                               font=font_cjk(10), padx=14, cursor="hand2")
        self.rerun.pack(side="right", padx=(0, 10))
        tk.Label(foot, text=READ_ONLY, bg=BG, fg=FAINT, font=font_cjk(8),
                 anchor="w", justify="left").pack(side="left")

        wrap = uistate.scale(840, self.dpi)
        self.summary = tk.Frame(win, bg=BG)
        self.summary.pack(side="bottom", fill="x", padx=24, pady=(4, 0))
        self.best = tk.Label(self.summary, text="", bg=BG, fg=ACCENT, font=font_cjk(11), anchor="w", justify="left",
                             wraplength=wrap)
        self.best.pack(fill="x")
        self.reason = tk.Label(self.summary, text="", bg=BG, fg=MUTED, font=font_cjk(9), anchor="w", justify="left",
                               wraplength=wrap)
        self.reason.pack(fill="x")
        self.notes = tk.Label(self.summary, text="", bg=BG, fg=UPDATE, font=font_cjk(9), anchor="w", justify="left",
                              wraplength=wrap)
        self.notes.pack(fill="x", pady=(4, 0))

        self.table = tk.Frame(win, bg=SURFACE)
        self.rframe = tk.Frame(win, bg=SURFACE)
        self.rtext = tk.Text(self.rframe, bg=SURFACE, fg=INK, font=font_mono(9), relief="flat", wrap="none",
                             height=12, padx=8, pady=6, cursor="arrow", highlightthickness=0)
        bar = tk.Scrollbar(self.rframe, orient="vertical", command=self.rtext.yview)
        hbar = tk.Scrollbar(self.rframe, orient="horizontal", command=self.rtext.xview)
        self.rtext.configure(yscrollcommand=bar.set, xscrollcommand=hbar.set)
        bar.pack(side="right", fill="y")
        hbar.pack(side="bottom", fill="x")
        self.rtext.pack(side="left", fill="both", expand=True)
        self.rtext.tag_configure("head", foreground=INK, font=font_cjk(10))
        self.rtext.tag_configure("best", background=ACCENT_SOFT, foreground=ACCENT)
        self.rtext.tag_configure("muted", foreground=MUTED)
        self.rtext.tag_configure("warn", foreground=UPDATE)
        self.rtext.configure(state="disabled")
        self._layout()

    def _layout(self) -> None:
        if self.closed:
            return
        mode = self.running_mode or self.mode.get()
        self.table.pack_forget()
        self.rframe.pack_forget()
        if mode in ("atas", "all"):
            self.table.pack(fill="x", padx=24, pady=(10, 6))
        if mode in ("rithmic", "all"):
            self.rframe.pack(fill="both", expand=True, padx=24, pady=(6, 6))

    def _mode_changed(self) -> None:
        if self.closed:
            return
        if not (self.thread and self.thread.is_alive()):
            self._layout()

    def _cell(self, row: int, col: int, text: str, fg: str, bg: str, mono: bool = False) -> None:
        tk.Label(self.table, text=text, bg=bg, fg=fg, font=font_mono(9) if mono else font_cjk(9),
                 anchor="e" if 2 <= col <= 7 else "w", padx=8, pady=3).grid(row=row, column=col, sticky="ew")

    def _paint_table(self) -> None:
        for child in self.table.winfo_children():
            child.destroy()
        cfg = self.config
        ports = {n.port for n in cfg.nodes} if cfg else {nodetest.PORT}
        tcp_head = f"TCP {ports.pop()}" if len(ports) == 1 else "TCP"
        for col, name in enumerate(COLUMNS):
            self._cell(0, col, tcp_head if name == "TCP" else name, FAINT, SURFACE)
            # 多余的宽度给最后的说明列；窗口太窄时也是它先被压缩，IP 和数字列保持完整
            self.table.grid_columnconfigure(col, weight=1 if col == len(COLUMNS) - 1 else 0)
        best = self.report.best if self.report else None
        for i, r in enumerate(self.rows, start=1):
            is_best = r is best
            bg = ACCENT_SOFT if is_best else SURFACE
            fg = ACCENT if is_best else INK
            if self.report:
                tail = "推荐" if is_best else (r.error or ("TCP 连不上" if not r.tcp and r.tcp_sent else ""))
            else:
                tail = self.stages[i - 1] if i - 1 < len(self.stages) else ""
            ip = r.host if not r.ip or r.ip == r.host else f"{r.host} → {r.ip}"
            if r.tcp:
                tcp = f"{r.tcp_avg:g} ms"
            elif r.tcp_sent:
                tcp = r.tcp_error or "失败"
            else:
                tcp = "—"
            values = [
                r.name, ip,
                nodetest.fmt_ms(r.avg_ping), nodetest.fmt_ms(r.min_ping), nodetest.fmt_ms(r.max_ping),
                nodetest.fmt_pct(r.loss) if r.ping_sent else "—",
                tcp,
                nodetest.fmt_score(r) if self.report else "",
                tail,
            ]
            for col, value in enumerate(values):
                color = fg
                if col == 8 and not is_best:
                    color = UPDATE if self.report and value else MUTED
                if col == 8 and r.proxy and self.report:
                    value = (value + " " if value else "") + "⚠ 可能被代理"
                    color = UPDATE
                self._cell(i, col, value, color, bg, mono=2 <= col <= 7)

    # ------------------------------------------------------------ Rithmic 结果
    @staticmethod
    def _endpoint_tcp(r) -> str:
        if r.error:
            return r.error
        if r.tcp:
            return f"TCP {r.tcp_avg:g} ms" + (f"（失败 {nodetest.fmt_pct(r.tcp_fail)}）" if r.tcp_fail else "")
        if r.tcp_sent:
            return f"TCP {r.tcp_error or '失败'}"
        return "未测"

    def rithmic_lines(self) -> list[tuple[str, str]]:
        """Rithmic 结果的每一行（文字, 样式）。按网关分组，推荐的网关在最前面。"""
        rep = self.rreport
        if rep is None:
            return [(self.rprogress or "等待…", "muted")]
        lines: list[tuple[str, str]] = []
        best = rep.best
        for g in rep.gateways:
            b = g.broker
            mark = "★ " if g is best else "  "
            name = f"{mark}{g.name}"
            score = rithmictest.fmt_score(g)
            if b is None:
                server = "没有网关服务器地址"
            else:
                server = f"{b.host}:{b.port}  {self._endpoint_tcp(b)}"  # IP 在“显示每个地址”里
            ping = f"  ping {b.avg_ping:g} ms" if b is not None and b.avg_ping is not None else ""
            fast = nodetest.fmt_ms(g.fastest)
            med = nodetest.fmt_ms(g.median)
            text = (f"{name:<23}评分 {score:<6}{server}{ping}"
                    f"  ·  可达 {g.reachable}/{g.total} · 最快 {fast} / 中位 {med} ms")
            if g.proxy:
                text += "  ⚠ 可能被代理"
            style = "best" if g is best else ("warn" if g.score >= rithmictest.UNUSABLE or g.proxy else "head")
            lines.append((text, style))
            if self.show_all.get():
                for e, r in g.endpoints:
                    roles = "/".join(rithmictest.ROLE_NAMES.get(x, x) for x in e.roles)
                    ip = f" → {r.ip}" if r.ip else ""
                    ping = f"  ping {r.avg_ping:g} ms" if r.avg_ping is not None else ""
                    warn = f"  ⚠ {r.proxy}" if r.proxy else ""
                    bad = bool(r.error or (r.tcp_sent and not r.tcp) or r.proxy)
                    lines.append((f"      {roles} {e.host}:{e.port}{ip}  {self._endpoint_tcp(r)}{ping}{warn}",
                                  "warn" if bad else "muted"))
        return lines

    def _paint_rithmic(self) -> None:
        if self.closed:
            return
        top = self.rtext.yview()[0]
        self.rtext.configure(state="normal")
        self.rtext.delete("1.0", "end")
        for text, style in self.rithmic_lines():
            self.rtext.insert("end", text + "\n", style)
        self.rtext.configure(state="disabled")
        self.rtext.yview_moveto(top)

    # ------------------------------------------------------------ 运行
    def start(self) -> None:
        if self.closed or (self.thread and self.thread.is_alive()):
            return
        mode = self.mode.get()
        self.running_mode = mode
        self._layout()
        try:
            self.config = self.tools["load_config"]()
        except Exception as exc:  # 配置坏了也要能测
            diag.error("nodetest.config", exc)
            self.config = nodetest.Config(list(nodetest.DEFAULT_NODES))
        cfg = self.config
        parts = []
        if mode in ("atas", "all"):
            parts.append(f"ATAS 节点：ping {cfg.ping_count} 次 · TCP {cfg.tcp_count} 次 · 超时 {cfg.timeout_ms} ms")
        if mode in ("rithmic", "all"):
            ping = f" · ping {rithmictest.PING_COUNT} 次" if self.rping.get() else ""
            parts.append(f"Rithmic 网关：每个地址 TCP {rithmictest.TCP_COUNT} 次{ping} · "
                         f"最多 {self.tools['workers']} 个并发")
        self.params.configure(text="　｜　".join(parts) + " · 评分越低越好")
        self.rows = [nodetest.NodeResult(n.name, n.host, n.port) for n in cfg.nodes] if mode != "rithmic" else []
        self.stages = ["等待"] * len(self.rows)
        self.report = None
        self.rreport = None
        self.rprogress = "等 ATAS 节点测完…" if mode == "all" else "等待…"
        self.best.configure(text="")
        self.reason.configure(text="")
        self.notes.configure(text=cfg.warning)
        self.status.configure(text="测速中…", fg=MUTED)
        self.rerun.configure(state="disabled")
        for b in (*self.mode_buttons, self.rping_box):
            b.configure(state="disabled")
        self._paint_table()
        self._paint_rithmic()
        self.cancel_event = threading.Event()
        self.events = queue.Queue()
        # 线程只拿到 tools 和队列，不引用窗口本身：否则窗口对象可能在后台线程里被回收，
        # Tk 变量的析构跑在错误的线程上会让 Tcl 直接崩溃
        args = (dict(self.tools), cfg, mode, self.rping.get(), self.cancel_event, self.events)
        self.thread = threading.Thread(target=NodeTestWindow._work, args=args, daemon=True)
        self.thread.start()
        if self.poll_id is None:
            self.poll_id = self.win.after(self.POLL_MS, self._poll)

    @staticmethod
    def _work(tools: dict, cfg, mode: str, rping: bool, cancel: threading.Event, events: queue.Queue) -> None:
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
                )
                events.put(("rithmic", rreport))
            events.put(("done",))
        except Exception as exc:
            diag.error("nodetest.run", exc)
            events.put(("failed", str(exc)))

    def _poll(self) -> None:
        self.poll_id = None
        if self.closed:
            return
        changed = rchanged = False
        try:
            while True:
                event = self.events.get_nowait()
                kind = event[0]
                if kind == "progress":
                    changed = True
                    _, index, result, stage = event
                    if index < len(self.rows):
                        self.rows[index] = result
                        self.stages[index] = stage
                        done = sum(1 for s in self.stages if s in ("完成", "失败"))
                        self.status.configure(text=f"测速中… {result.name} {stage}（{done}/{len(self.rows)}）")
                elif kind == "atas":
                    changed = True
                    self._show_atas(event[1])
                elif kind == "rprogress":
                    rchanged = True
                    _, done, total, text = event
                    self.rprogress = f"Rithmic 测速中… {done}/{total}  {text}"
                    self.status.configure(text=f"Rithmic 测速中…（{done}/{total}）")
                elif kind == "rithmic":
                    rchanged = True
                    self.rreport = event[1]
                elif kind == "done":
                    changed = rchanged = True
                    self._finish()
                else:
                    self.status.configure(text=f"测速出错：{event[1]}", fg=UPDATE)
                    self._unlock()
        except queue.Empty:
            pass
        if changed and not self.closed:
            self._paint_table()
        if (changed or rchanged) and not self.closed:
            self._paint_rithmic()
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
        ok = (report is None or report.best is not None) and (rrep is None or rrep.best is not None)
        self.best.configure(text="\n".join(best_lines), fg=ACCENT if ok else UPDATE)
        self.reason.configure(text="\n".join(reasons))
        if report is not None or rrep is not None:
            self.notes.configure(text="\n".join(notes))

    def _unlock(self) -> None:
        self.rerun.configure(state="normal")
        for b in (*self.mode_buttons, self.rping_box):
            b.configure(state="normal")
        self.running_mode = ""

    def _finish(self) -> None:
        report, rrep = self.report, self.rreport
        cancelled = (report is not None and report.cancelled) or (rrep is not None and rrep.cancelled)
        when = (rrep or report).when if (rrep or report) else ""
        ok = (report is None or report.best is not None) and (rrep is None or rrep.best is not None)
        self.status.configure(text="已取消" if cancelled else f"完成 · {when[11:]}", fg=OK if ok else UPDATE)
        self._unlock()
        if report is None and rrep is None:
            return
        try:
            self.tools["save"](report, rrep)
        except Exception as exc:
            diag.error("nodetest.save", exc)
        if self.on_done:
            self.on_done(report, rrep)

    # ------------------------------------------------------------ 关闭
    def close(self) -> None:
        """关窗即取消：后台线程在下一次 ping / TCP 之间看到取消就退出，最多再等一个超时。"""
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
        # Tk 变量在主线程里释放：留到循环垃圾回收时，可能在测速的工作线程里析构，Tcl 会报错甚至崩溃
        self.mode = self.rping = self.show_all = None

    def lift(self) -> None:
        try:
            self.win.deiconify()
            self.win.lift()
            self.win.focus_force()
        except tk.TclError:
            pass

    def table_text(self) -> list[list[str]]:
        """表格当前显示的文字（测试用）。"""
        grid: dict[tuple[int, int], str] = {}
        for child in self.table.winfo_children():
            info = child.grid_info()
            grid[(int(info["row"]), int(info["column"]))] = child.cget("text")
        rows = max((r for r, _ in grid), default=-1) + 1
        return [[grid.get((r, c), "") for c in range(len(COLUMNS))] for r in range(rows)]

    def rithmic_text(self) -> str:
        return self.rtext.get("1.0", "end")
