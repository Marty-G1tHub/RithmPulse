"""节点测速窗口（1.0.4）。测量在后台线程里跑，界面不卡；关窗即取消。只读建议，不改 ATAS 设置。"""
from __future__ import annotations

import copy
import queue
import threading
import tkinter as tk

import diag
import nodetest
import uistate
from theme import ACCENT, ACCENT_SOFT, BG, FAINT, INK, MUTED, OK, SELECT, SURFACE, UPDATE, Hairline, font_cjk, font_mono

COLUMNS = ("节点", "IP", "平均 ping", "最小", "最大", "丢包", "TCP", "评分", "")
READ_ONLY = "只读建议：不会修改 ATAS 的任何设置，换节点请在 ATAS 里自己选。"


def default_tools() -> dict:
    return {
        "load_config": nodetest.load_config,
        "make_pinger": nodetest.make_pinger,
        "connect": nodetest.tcp_connect_ms,
        "resolver": nodetest.resolve,
        "gap": 0.1,
        "save": nodetest.save_last,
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
        self.win.geometry(f"{uistate.scale(780, dpi)}x{uistate.scale(460, dpi)}")
        self.win.minsize(uistate.scale(560, dpi), uistate.scale(320, dpi))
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
        self.params = tk.Label(win, text="", bg=BG, fg=FAINT, font=font_cjk(9), anchor="w", justify="left")
        self.params.pack(fill="x", padx=24)
        Hairline(win).pack(fill="x", pady=(8, 0))
        self.table = tk.Frame(win, bg=SURFACE)
        self.table.pack(fill="x", padx=24, pady=(10, 6))
        wrap = uistate.scale(720, self.dpi)
        self.best = tk.Label(win, text="", bg=BG, fg=ACCENT, font=font_cjk(11), anchor="w", justify="left", wraplength=wrap)
        self.best.pack(fill="x", padx=24, pady=(6, 0))
        self.reason = tk.Label(win, text="", bg=BG, fg=MUTED, font=font_cjk(9), anchor="w", justify="left", wraplength=wrap)
        self.reason.pack(fill="x", padx=24)
        self.notes = tk.Label(win, text="", bg=BG, fg=UPDATE, font=font_cjk(9), anchor="w", justify="left", wraplength=wrap)
        self.notes.pack(fill="x", padx=24, pady=(4, 0))
        foot = tk.Frame(win, bg=BG)
        foot.pack(side="bottom", fill="x", padx=24, pady=(6, 14))
        self.close_btn = tk.Button(foot, text="关闭", command=self.close, relief="flat", bg=SELECT, fg=INK,
                                   font=font_cjk(10), padx=14, cursor="hand2")
        self.close_btn.pack(side="right")
        self.rerun = tk.Button(foot, text="重新测速", command=self.start, relief="flat", bg=ACCENT_SOFT, fg=ACCENT,
                               font=font_cjk(10), padx=14, cursor="hand2")
        self.rerun.pack(side="right", padx=(0, 10))
        where = str(nodetest.config_path()).replace("/", "\\")
        tk.Label(foot, text=f"{READ_ONLY}\n节点列表：{where}", bg=BG, fg=FAINT, font=font_cjk(8),
                 anchor="w", justify="left").pack(side="left")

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

    # ------------------------------------------------------------ 运行
    def start(self) -> None:
        if self.closed or (self.thread and self.thread.is_alive()):
            return
        try:
            self.config = self.tools["load_config"]()
        except Exception as exc:  # 配置坏了也要能测
            diag.error("nodetest.config", exc)
            self.config = nodetest.Config(list(nodetest.DEFAULT_NODES), warning=f"读取节点列表出错：{exc}")
        cfg = self.config
        self.params.configure(
            text=f"每个节点 ping {cfg.ping_count} 次 · TCP 连接 {cfg.tcp_count} 次 · 超时 {cfg.timeout_ms} ms"
                 f" · 节点来自 {cfg.source} · 评分越低越好")
        self.rows = [nodetest.NodeResult(n.name, n.host, n.port) for n in cfg.nodes]
        self.stages = ["等待"] * len(self.rows)
        self.report = None
        self.best.configure(text="")
        self.reason.configure(text="")
        self.notes.configure(text=cfg.warning)
        self.status.configure(text="测速中…", fg=MUTED)
        self.rerun.configure(state="disabled")
        self._paint_table()
        self.cancel_event = threading.Event()
        self.events = queue.Queue()
        self.thread = threading.Thread(target=self._work, args=(cfg, self.cancel_event, self.events), daemon=True)
        self.thread.start()
        if self.poll_id is None:
            self.poll_id = self.win.after(self.POLL_MS, self._poll)

    def _work(self, cfg, cancel: threading.Event, events: queue.Queue) -> None:
        pinger = None
        try:
            pinger = self.tools["make_pinger"]()

            def progress(index, result, stage):
                events.put(("progress", index, copy.deepcopy(result), stage))

            report = nodetest.run(cfg, progress, cancel, pinger, self.tools["connect"], self.tools["resolver"],
                                  gap=self.tools["gap"])
            events.put(("done", report))
        except Exception as exc:
            diag.error("nodetest.run", exc)
            events.put(("failed", str(exc)))
        finally:
            if pinger is not None and hasattr(pinger, "close"):
                pinger.close()

    def _poll(self) -> None:
        self.poll_id = None
        if self.closed:
            return
        changed = False
        try:
            while True:
                event = self.events.get_nowait()
                changed = True
                if event[0] == "progress":
                    _, index, result, stage = event
                    if index < len(self.rows):
                        self.rows[index] = result
                        self.stages[index] = stage
                        done = sum(1 for s in self.stages if s in ("完成", "失败"))
                        self.status.configure(text=f"测速中… {result.name} {stage}（{done}/{len(self.rows)}）")
                elif event[0] == "done":
                    self._finish(event[1])
                else:
                    self.status.configure(text=f"测速出错：{event[1]}", fg=UPDATE)
                    self.rerun.configure(state="normal")
        except queue.Empty:
            pass
        if changed and not self.closed:
            self._paint_table()
        running = self.thread is not None and self.thread.is_alive()
        if not self.closed and (running or not self.events.empty()):
            self.poll_id = self.win.after(self.POLL_MS, self._poll)

    def _finish(self, report: nodetest.Report) -> None:
        self.report = report
        self.rows = list(report.results)
        best = report.best
        if best:
            self.best.configure(text=f"推荐节点：{best.name}（{best.host}）", fg=ACCENT)
        else:
            self.best.configure(text="没有可用节点。请检查网络、代理或防火墙。", fg=UPDATE)
        self.reason.configure(text=f"原因：{report.reason()}" if best else "")
        self.notes.configure(text="\n".join(report.notes()))
        self.status.configure(text=f"完成 · {report.when[11:]}" if not report.cancelled else "已取消",
                              fg=OK if best else UPDATE)
        self.rerun.configure(state="normal")
        try:
            self.tools["save"](report)
        except Exception as exc:
            diag.error("nodetest.save", exc)
        if self.on_done:
            self.on_done(report)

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
