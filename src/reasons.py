"""1.0.3：实时延迟读不到时，说清楚是哪个原因。

输入来自三处：探针写的 live 文件（collector 解析出的 probe_state）、
ProbeSupervisor 的 status（部署 / 启动 / 退出码）、探针日志最后一行。
输出一条最要紧的原因：short 放底栏（一行），detail 放详情页。
纯函数，不碰 Tk，便于测试。
"""
from __future__ import annotations

import os
import tempfile
from dataclasses import dataclass
from pathlib import Path

import version

PROBE_LOG_NAME = "ATASX-liveprobe.log"  # 与 LiveProbe 约定的兼容名
PREFIX = "读不到实时延迟："
STARTING_GRACE = 15.0
SHORT_ERR = 48


@dataclass(frozen=True)
class Reason:
    key: str
    short: str
    detail: str

    @property
    def footer(self) -> str:
        return PREFIX + self.short


def _hex(code: int | None) -> str:
    if code is None:
        return "?"
    return f"0x{code & 0xFFFFFFFF:08X}" if code < 0 or code > 0xFFFF else str(code)


def _clip(text: str, limit: int = SHORT_ERR) -> str:
    text = " ".join((text or "").split())
    return text if len(text) <= limit else text[: limit - 1] + "…"


def _secs(sec) -> str:
    if not isinstance(sec, (int, float)) or sec < 0:
        return ""
    sec = int(sec)
    return f"已 {sec} 秒" if sec < 120 else f"已 {sec // 60} 分钟"


def explain(
    snap: dict,
    status: dict | None,
    now: float,
    variant: str = version.VARIANT,
    ver: str = version.VERSION,
    last_log: str = "",
) -> Reason | None:
    """snap 用实时数时返回 None；否则返回最要紧的一条原因。"""
    if snap.get("latency_source") == "live":
        return None
    status = status or {}
    kind = status.get("kind") or ""
    code = status.get("code")
    state = snap.get("probe_state") or ""  # 只有探针活着（序号在走）时才有值

    # 1. ATAS 都没开，其余无从谈起
    if kind == "no_atas" or state == "no_atas":
        return Reason("no_atas", "ATAS 未运行（找不到 OFT.PlatformX.exe 进程）",
                      "没有找到 ATAS 进程 OFT.PlatformX.exe。打开 ATAS 后几秒内会自动连上探针；在那之前只显示 app 日志里的延迟。")

    # 2. 探针活着：以它写的状态为准
    if state == "access_denied":
        return Reason("access_denied", "权限不足（ATAS 以管理员身份运行）→ 请以管理员身份运行 RithmPulse",
                      "探针打不开 ATAS 进程（OpenProcess 拒绝访问，错误 5）。通常是 ATAS 以管理员身份运行而 RithmPulse 没有。"
                      "右键 RithmPulse →「以管理员身份运行」，或让 ATAS 以普通权限运行。")
    if state == "incompatible":
        return Reason("incompatible", "ATAS 版本不兼容（内存里找不到延迟对象的类型）",
                      "探针附着到了 ATAS，但没找到 ConnectorLatencyAdapter 或认不出延迟字段（日志里是 mt missing / "
                      f"latency fields ambiguous / no CLR）。ATAS 可能更新了内部结构，请把 %TEMP%\\{PROBE_LOG_NAME} 发给开发者。")
    if state == "scanning":
        took = _secs(snap.get("probe_state_sec"))
        return Reason("scanning", f"正在扫描 ATAS 内存（{took}）" if took else "正在扫描 ATAS 内存",
                      "正在 ATAS 进程里查找延迟对象，通常几秒到十余秒。扫描期间显示 app 日志里的延迟。")
    if state == "not_found":
        return Reason("not_found", "内存里还没找到延迟对象，稍后重新扫描",
                      "探针在 ATAS 内存里没找到可用的延迟对象（可能行情连接（Rithmic / dxFeed）还没建立，或对象刚被移动），"
                      "会自动退避重试重新扫描（5 秒起）。")
    if state == "zero":
        return Reason("zero", "行情未连接（内存读数为 0）",
                      "找到了延迟对象，但读数是 0，说明 ATAS 的行情连接还没收到数据。连上行情后自动切到实时数。")
    if state == "stale":
        return Reason("stale", "内存读数 1 分钟没变化（数值停滞），正在重新查找",
                      "读到的延迟一分钟都没变，可能连接已断、休市或对象已失效。探针会自动重新查找新的延迟对象"
                      "（并保留停滞状态，不会把旧数冒充成实时数），期间用 app 日志的值。")
    if state == "error":
        err = _clip(last_log)
        return Reason("error", f"探针出错（{err}）" if err else "探针出错",
                      f"探针运行出错：{last_log or '未知错误'}。完整记录见 %TEMP%\\{PROBE_LOG_NAME}。")
    if snap.get("live_market_down"):
        return Reason("market_down", "行情连接已断开，不采用内存读数",
                      "Rithmic rlog 显示 Market Data 连接已断开，且当前行情源不是 dxFeed，内存里的旧读数不可信，所以不显示实时数。")

    # 3. 探针没活着：看监视器这边启动它时出了什么事
    if kind == "runtime":
        if variant == version.BUNDLED:
            return Reason("runtime", f"内置 .NET 启动失败（退出码 {_hex(code)}），请重新下载",
                          "这是自带 .NET 的版本，探针却报告找不到运行时，安装包可能不完整或被杀毒软件改动。"
                          "请重新下载并核对 SHA256。")
        alt = version.exe_name(ver, version.BUNDLED)
        return Reason("runtime", f"缺少 .NET 8 运行时 x64 → 请安装，或改用 {alt}",
                      f"探针启动即退出，退出码 {_hex(code)}（找不到 .NET 运行时）。安装「.NET 8 Desktop/.NET Runtime x64」，"
                      f"或从 Releases 下载自带 .NET 的 {alt}，无需安装运行时。")
    if kind == "deploy":
        return Reason("deploy", "探针文件缺失或无法写入（可能被杀毒软件拦截）",
                      f"无法把 LiveProbe.exe 放到 %LOCALAPPDATA%\\RithmPulse\\hooks：{status.get('text') or '未知原因'}。"
                      "请检查杀毒软件隔离区，把 RithmPulse 加入白名单后重开。")
    if kind == "spawn":
        err = _clip(status.get("text") or "")
        return Reason("spawn", "探针无法启动（可能被杀毒软件拦截）",
                      f"启动 LiveProbe.exe 失败：{err or '未知原因'}。请检查杀毒软件隔离区或白名单。")
    if kind == "quick_exit":
        return Reason("quick_exit", f"探针启动后立即退出（退出码 {_hex(code)}，可能被杀毒软件拦截）",
                      f"LiveProbe.exe 启动后很快退出，退出码 {_hex(code)}。若反复出现，检查杀毒软件，"
                      f"并查看 %TEMP%\\{PROBE_LOG_NAME}。")
    if kind == "starting" and now - (status.get("since") or 0.0) < STARTING_GRACE:
        return Reason("starting", "正在启动探针", "探针刚启动，几秒内会开始输出。")
    if kind in ("starting", "external"):
        return Reason("no_response", "探针没有响应（可能被杀毒软件拦截）",
                      f"探针进程在运行，但 %TEMP%\\ATASX-rithmic-live.txt 超过 8 秒没有更新。可能被杀毒软件挂起，"
                      f"详见 %TEMP%\\{PROBE_LOG_NAME}。")
    if state == "ok":  # 探针有读数但不可用的其余情况
        return None
    return Reason("waiting", "正在连接探针", "正在检查 ATAS 并启动探针。")


def probe_log_path() -> Path:
    return Path(os.environ.get("TEMP") or tempfile.gettempdir()) / PROBE_LOG_NAME


class LastLine:
    """探针日志的最后一行（去掉时间戳）。文件没变就用缓存。"""

    def __init__(self, path: Path | None = None) -> None:
        self.path = path or probe_log_path()
        self._sig = None
        self._line = ""

    def read(self) -> str:
        try:
            st = self.path.stat()
        except OSError:
            return ""
        sig = (st.st_mtime_ns, st.st_size)
        if sig != self._sig:
            self._sig = sig
            try:
                with open(self.path, "rb") as handle:
                    handle.seek(max(0, st.st_size - 4096))
                    tail = handle.read().decode("utf-8", errors="replace")
            except OSError:
                return self._line
            rows = [r.strip() for r in tail.splitlines() if r.strip()]
            line = rows[-1] if rows else ""
            # 探针的行以 "yyyy-MM-dd HH:mm:ss " 开头
            if len(line) > 20 and line[4] == "-" and line[13] == ":":
                line = line[20:]
            self._line = line
        return self._line


def annotate(snap: dict, status: dict | None, now: float, last_line: LastLine | None = None,
             variant: str = version.VARIANT, ver: str = version.VERSION) -> Reason | None:
    """把原因写进快照：probe_reason（键）、probe_note（底栏一行）、probe_detail（详情页）。"""
    log = last_line.read() if last_line is not None and snap.get("probe_state") == "error" else ""
    reason = explain(snap, status, now, variant=variant, ver=ver, last_log=log)
    snap["probe_reason"] = reason.key if reason else ""
    snap["probe_note"] = reason.footer if reason else ""
    snap["probe_detail"] = reason.detail if reason else ""
    return reason
