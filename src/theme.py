"""纸墨 UI 令牌与自绘控件（paper-ink-ui 规范）。

14 色锁死，色值只许出现在这里；界面代码只引用令牌名。
数值只出自规范权威令牌表，改值先记决策。
"""
from __future__ import annotations

import ctypes
import functools
import tkinter as tk
from tkinter import ttk

# color：十四色
BG = "#EBE8E1"            # color.paper 窗口底面（纸）
SURFACE = "#F6F4EE"       # color.surface 书页容器、浮起面
INK = "#161513"           # color.ink 主前景（墨）
ACCENT = "#243F38"        # color.accent 忙碌线、选中竖条、主按钮
UPDATE = "#8C4620"        # color.state.update 仅异常/可更新状态
OK = "#3A5A47"            # color.state.ok 仅正常/已最新状态
MUTED = "#7A756C"         # color.muted 次级文字
FAINT = "#A8A398"         # color.faint 弱文字、禁用变淡
LINE = "#D4CFC5"          # color.line Hairline 与描边
HAIR = "#C9C3B8"          # color.hair 滚动条滑块、行 hover 竖线
ACCENT_SOFT = "#E3E8E5"   # color.accentSoft ghost hover 淡底、普通按钮按下底
SELECT = "#E4E7E1"        # color.select 选中行、普通按钮 hover 底、accent 禁用底
ON_ACCENT = "#F4F1EA"     # color.onAccent accent 面上文字
ACCENT_HOVER = "#1B322C"  # color.accentHover accent hover 底

# size
CONTROL_H = 34        # size.controlH 工具区控件等高
DETAIL_W = 300        # size.detail 册页列 minsize，weight 为零
ROW_H = 56            # size.row 列表行高
SELECT_BAR_W = 3      # size.selectBar 选中竖条宽
HOVER_BAR_W = 2       # size.hoverBar 未选中行 hover 竖线宽
HAIRLINE_H = 1        # size.hairline 分隔线与描边厚
SCROLLBAR_W = 8       # size.scrollbar Quiet 滚动条宽

# space
PAGE_PAD = 32                       # space.page 页面左右边距
DETAIL_PAD = 24                     # space.detailPad 册页内留白
DETAIL_WRAP = DETAIL_W - DETAIL_PAD * 2  # space.detailWrap 册页文本宽
ROW_PAD_L = 20                      # space.rowPadL 列表行左内距
ROW_PAD_R = 16                      # space.rowPadR 列表行右内距
BTN_X = 16                          # space.btnX 普通与 accent 按钮左右内距
GHOST_X = 10                        # space.ghostX ghost 左右内距
CHIP_X = 12                         # space.chipX 芯片左右内距
TOOL_GAP = 8                        # space.toolGap 工具区相邻控件间距
HEAD_Y = (22, 12)                   # space.headY 顶栏上下距
TOOL_Y = (12, 12)                   # space.toolY 工具区上下距
BUSY_GAP = 10                       # space.busyGap 书页与忙碌线间距
FOOT_Y = (4, 16)                    # space.footY 页脚上下距

# type：字号阶梯，不自创新档
TYPE_DISPLAY = 26     # type.display 顶栏应用名
TYPE_TITLE = 15       # type.title 册页名、弹窗标题，均 bold
TYPE_ROW_NAME = 11    # type.rowName 列表行名称，选中行 bold
TYPE_BODY = 10        # type.body 正文、普通按钮
TYPE_CAPTION = 9      # type.caption 状态字、芯片、ghost、标签
TYPE_MONO = 9         # type.mono 列表版本对
TYPE_MONO_DETAIL = 10  # type.monoDetail 册页版本值


def enable_dpi() -> None:
    """Declare system DPI awareness before any window exists.

    An unaware process is bitmap-stretched, and the taskbar enlarges a
    96 DPI icon. Per-monitor v2 hangs this Tk build, so stay on system.
    """
    try:
        awareness = ctypes.c_int()
        if ctypes.windll.shcore.GetProcessDpiAwareness(None, ctypes.byref(awareness)) == 0:
            if awareness.value != 0:
                return
    except Exception:
        pass
    try:
        # 1 = PROCESS_SYSTEM_DPI_AWARE
        if ctypes.windll.shcore.SetProcessDpiAwareness(1) == 0:
            return
    except Exception:
        pass
    try:
        ctypes.windll.user32.SetProcessDPIAware()
    except Exception:
        pass


@functools.lru_cache(maxsize=1)
def _families() -> frozenset:
    """枚举一次系统字体就够了（1.0 修复 P9：以前每次取字体都枚举一遍）。"""
    try:
        import tkinter.font as tkfont

        return frozenset(tkfont.families())
    except Exception:
        return frozenset()


@functools.lru_cache(maxsize=None)
def _pick(*names: str) -> str:
    available = _families()
    for name in names:
        if name in available:
            return name
    return names[-1]


def font_ui(size: int, weight: str = "normal") -> tuple:
    return (_pick("Segoe UI", "Microsoft YaHei UI", "TkDefaultFont"), size, weight)


def font_cjk(size: int, weight: str = "normal") -> tuple:
    return (_pick("Microsoft YaHei UI", "Microsoft YaHei", "Segoe UI"), size, weight)


def font_display(size: int) -> tuple:
    return (_pick("Segoe UI Light", "Segoe UI", "Microsoft YaHei UI"), size)


def font_mono(size: int, weight: str = "normal") -> tuple:
    return (_pick("Cascadia Mono", "Consolas", "Courier New"), size, weight)


class Hairline(tk.Frame):
    """size.hairline 分隔线，色 color.line；忙碌时整线切 color.accent。"""

    def __init__(self, master) -> None:
        super().__init__(master, bg=LINE, height=HAIRLINE_H, highlightthickness=0)
        self.pack_propagate(False)
        self.grid_propagate(False)

    def set_busy(self, busy: bool) -> None:
        self.configure(bg=ACCENT if busy else LINE)


class FlatButton(tk.Frame):
    """自绘文字按钮：普通 / ghost / accent 三型，真禁用，按下态。

    fixed_h 给定像素高（工具区等高，调用方按 DPI 缩放后传入）；
    base_bg 是 ghost 常态底色（册页内 SURFACE，页脚 BG）。
    兼容 tk.Button 式 configure(state="normal"/"disabled") 与 cget("state")。
    """

    def __init__(
        self,
        master,
        text: str,
        command=None,
        *,
        accent: bool = False,
        ghost: bool = False,
        fixed_h: int | None = None,
        base_bg: str | None = None,
    ) -> None:
        self._cmd = command
        self._accent = accent
        self._ghost = ghost
        self._enabled = True
        self._hover = False
        self._pressed = False
        self._base_bg = base_bg or BG
        self._text = text
        self._font = font_cjk(TYPE_CAPTION if ghost else TYPE_BODY)
        self._padx = GHOST_X if ghost else BTN_X
        super().__init__(
            master,
            cursor="hand2",
            takefocus=True,
            highlightthickness=HAIRLINE_H,
            highlightcolor=ACCENT,
        )
        self._label = tk.Label(
            self, text=text, font=self._font, padx=self._padx, pady=3 if ghost else 8,
            anchor="center", takefocus=False,
        )
        self._label.pack(fill="both", expand=True)
        if fixed_h is not None:
            self.pack_propagate(False)
            self.grid_propagate(False)
            self.configure(height=fixed_h, width=self._text_width() + self._padx * 2 + 2)
        for widget in (self, self._label):
            widget.bind("<ButtonPress-1>", self._press)
            widget.bind("<ButtonRelease-1>", self._release)
            widget.bind("<Enter>", self._in)
            widget.bind("<Leave>", self._out)
        self.bind("<FocusIn>", lambda _e: self._paint())
        self.bind("<FocusOut>", lambda _e: self._paint())
        self.bind("<Return>", self._key_activate)
        self.bind("<space>", self._key_activate)
        self._paint()

    def _text_width(self) -> int:
        import tkinter.font as tkfont

        return tkfont.Font(font=self._font).measure(self._text)

    # 兼容 Button/Label 式读写：text 落到内层文字，state 落到真禁用
    def configure(self, cnf=None, **kw):  # type: ignore[override]
        if cnf:
            kw.update(cnf)
        if "state" in kw:
            self.set_enabled(kw.pop("state") != "disabled")
        if "text" in kw:
            self._text = kw.pop("text")
            if hasattr(self, "_label"):
                self._label.configure(text=self._text)
                if not self.pack_propagate():
                    self.configure(width=self._text_width() + self._padx * 2 + 2)
        return super().configure(**kw) if kw else None

    config = configure

    def cget(self, key):  # type: ignore[override]
        if key == "text":
            return self._text
        if key == "state":
            return "normal" if self._enabled else "disabled"
        if key in ("fg", "foreground", "bg"):
            return self._label.cget(key)
        return super().cget(key)

    def set_enabled(self, enabled: bool) -> None:
        """真禁用：变淡、不响应点击与键盘、不进 Tab 序。"""
        self._enabled = bool(enabled)
        super().configure(takefocus=self._enabled, cursor="hand2" if self._enabled else "")
        self._label.configure(cursor="hand2" if self._enabled else "")
        if not self._enabled:
            self._hover = False
            self._pressed = False
            try:
                if self.focus_get() is self:
                    self.master.focus_set()
            except Exception:
                pass
        self._paint()

    @property
    def enabled(self) -> bool:
        return self._enabled

    def _colors(self) -> tuple[str, str]:
        if not self._enabled:
            bg = SELECT if self._accent else (self._base_bg if self._ghost else SURFACE)
            return bg, FAINT
        if self._accent:
            if self._pressed:
                return INK, ON_ACCENT
            return (ACCENT_HOVER if self._hover else ACCENT), ON_ACCENT
        if self._ghost:
            if self._pressed:
                return SELECT, ACCENT
            if self._hover:
                return ACCENT_SOFT, ACCENT
            return self._base_bg, INK
        if self._pressed:
            return ACCENT_SOFT, INK
        return (SELECT if self._hover else SURFACE), INK

    def _paint(self) -> None:
        bg, fg = self._colors()
        border = LINE if (not self._accent and not self._ghost) else bg
        super().configure(bg=bg, highlightbackground=border)
        self._label.configure(bg=bg, fg=fg)

    def _inside(self) -> bool:
        x, y = self.winfo_pointerxy()
        return (self.winfo_rootx() <= x < self.winfo_rootx() + self.winfo_width()
                and self.winfo_rooty() <= y < self.winfo_rooty() + self.winfo_height())

    def _in(self, _e=None) -> None:
        if self._enabled:
            self._hover = True
            self._paint()

    def _out(self, _e=None) -> None:
        if self._inside():  # 边缘抖动不吞点击
            return
        self._hover = False
        self._pressed = False
        self._paint()

    def _press(self, _e=None) -> str:
        if not self._enabled:
            return "break"
        self.focus_set()
        self._pressed = True
        self._paint()
        return "break"

    def _release(self, _e=None) -> str:
        was = self._pressed
        self._pressed = False
        self._paint()
        if not self._enabled or not was or not self._inside():
            return "break"
        if self._cmd:
            self._cmd()
        return "break"

    def _key_activate(self, _e=None) -> str:
        if not self._enabled:
            return "break"
        self._pressed = True
        self._paint()
        self.after(90, self._key_release)
        if self._cmd:
            self._cmd()
        return "break"

    def _key_release(self) -> None:
        self._pressed = False
        if self.winfo_exists():
            self._paint()


def quiet_scrollbar(master) -> ttk.Scrollbar:
    """Quiet 滚动条：宽 size.scrollbar，无箭头，滑块 color.hair，槽 color.surface。

    必须改 ttk layout 只留槽与滑块，再设颜色与宽度；只设颜色去不掉箭头。主题 clam。
    """
    style = ttk.Style(master)
    try:
        style.theme_use("clam")
    except tk.TclError:
        pass
    style.layout(
        "Quiet.Vertical.TScrollbar",
        [("Vertical.Scrollbar.trough",
          {"children": [("Vertical.Scrollbar.thumb", {"expand": 1, "sticky": "nswe"})],
           "sticky": "ns"})],
    )
    style.configure(
        "Quiet.Vertical.TScrollbar",
        background=HAIR,
        troughcolor=SURFACE,
        bordercolor=SURFACE,
        borderwidth=0,
        relief="flat",
        width=SCROLLBAR_W,
        arrowsize=0,
    )
    style.map("Quiet.Vertical.TScrollbar", background=[("active", HAIR), ("pressed", HAIR)])
    return ttk.Scrollbar(master, orient="vertical", style="Quiet.Vertical.TScrollbar")
