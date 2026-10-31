"""节点测速（1.0.4）：对 ATAS 的 Rithmic 节点测 ICMP ping 和 TCP 6450 连接时间，给出推荐。

算法与 Marty 的 bat 脚本一致：每个节点 ping 10 次（平均 / 最小 / 最大 / 丢包），
TCP 连 3 次 6450 端口（超时 1500 ms），评分 = 平均 ping + 丢包% × 20 + TCP 平均 × 0.1，
TCP 全部失败再加 10000，评分最低的推荐。只读建议，不改 ATAS 的任何设置。

与脚本不同的地方（脚本里 ping 不通一律记 999999，节点等于不可用）：
- 所有节点都收不到 ICMP 回复（被防火墙 / 代理拦截，或系统 ICMP 接口不可用），但 TCP 能连：
  改为只按 TCP 评分，评分 = TCP 平均 + TCP 失败% × 20（“仅 TCP”模式），并在结果里说明。
- 其他节点 ping 得通、只有这个节点 ping 不通但 TCP 能连：评分 = 5000 + TCP 平均，
  排在所有 ping 得通的节点之后、TCP 连不上的节点（≥10000）之前。
- ping 和 TCP 都不通：999999，不推荐。

ICMP 用 Windows 的 IcmpSendEcho（iphlpapi，普通权限即可，不弹 ping.exe 窗口）；
TCP 用 socket，计时用 time.perf_counter（单调时钟）。纯标准库。
"""
from __future__ import annotations

import ipaddress
import json
import os
import socket
import struct
import tempfile
import threading
import time
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Callable

PORT = 6450
PING_COUNT = 10
TCP_COUNT = 3
TIMEOUT_MS = 1500
PING_TIMEOUT_MS = 1000

UNUSABLE = 999999.0
NO_TCP = 10000.0
PING_BLOCKED_BASE = 5000.0
MAX_NODES = 32

PROXY_NOTE = "结果可能被代理/TUN 干扰"


@dataclass(frozen=True)
class Node:
    name: str
    host: str
    port: int = PORT


DEFAULT_NODES = (
    Node("F2", "51.178.130.10"),
    Node("E2", "142.132.201.231"),
    Node("R2", "65.21.32.251"),
    Node("T2", "135.181.115.236"),
)


@dataclass
class Config:
    nodes: list[Node]
    ping_count: int = PING_COUNT
    tcp_count: int = TCP_COUNT
    timeout_ms: int = TIMEOUT_MS
    source: str = "内置节点列表"
    warning: str = ""


# ---------------------------------------------------------------- 配置


def config_path() -> Path:
    base = os.environ.get("LOCALAPPDATA") or tempfile.gettempdir()
    return Path(base) / "RithmPulse" / "nodes.json"


def _int(value, default: int, low: int, high: int) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        return default
    return min(max(value, low), high)


def _valid_host(host: str) -> bool:
    if not host or len(host) > 253 or any(c.isspace() for c in host):
        return False
    try:
        ipaddress.IPv4Address(host)
        return True
    except ValueError:
        pass
    labels = host.rstrip(".").split(".")
    return all(label and len(label) <= 63 and all(c.isalnum() or c == "-" for c in label) for label in labels)


def parse_config(text: str, source: str = "nodes.json") -> Config:
    """解析 nodes.json。可以是对象（带 nodes 和可选参数），也可以直接是节点数组。

    格式错误时整份退回内置默认值，并在 warning 里说明；单个坏节点跳过并说明。
    """
    try:
        data = json.loads(text)
    except ValueError as exc:
        return Config(list(DEFAULT_NODES), warning=f"{source} 不是有效的 JSON（{exc.msg}，第 {exc.lineno} 行），已用内置节点")
    if isinstance(data, list):
        data = {"nodes": data}
    if not isinstance(data, dict) or not isinstance(data.get("nodes"), list):
        return Config(list(DEFAULT_NODES), warning=f"{source} 里没有 nodes 数组，已用内置节点")
    port = _int(data.get("port"), PORT, 1, 65535)
    nodes: list[Node] = []
    bad: list[str] = []
    for index, item in enumerate(data["nodes"]):
        if not isinstance(item, dict):
            bad.append(f"第 {index + 1} 项")
            continue
        name = str(item.get("name") or "").strip()[:24]
        host = str(item.get("host") or "").strip()
        if not name or not _valid_host(host):
            bad.append(name or f"第 {index + 1} 项")
            continue
        nodes.append(Node(name, host, _int(item.get("port"), port, 1, 65535)))
    warning = ""
    if len(nodes) > MAX_NODES:
        warning = f"节点太多，只测前 {MAX_NODES} 个"
        nodes = nodes[:MAX_NODES]
    if bad:
        warning = (warning + "；" if warning else "") + f"跳过无效节点：{'、'.join(bad)}"
    if not nodes:
        return Config(list(DEFAULT_NODES), warning=f"{source} 里没有有效节点，已用内置节点")
    return Config(
        nodes,
        ping_count=_int(data.get("ping_count"), PING_COUNT, 1, 50),
        tcp_count=_int(data.get("tcp_count"), TCP_COUNT, 1, 20),
        timeout_ms=_int(data.get("timeout_ms"), TIMEOUT_MS, 100, 10000),
        source=source,
        warning=warning,
    )


def load_config(path: Path | None = None) -> Config:
    path = path or config_path()
    try:
        text = path.read_text(encoding="utf-8-sig")
    except FileNotFoundError:
        return Config(list(DEFAULT_NODES))
    except OSError as exc:
        return Config(list(DEFAULT_NODES), warning=f"读不了 {path.name}（{exc.strerror or exc}），已用内置节点")
    return parse_config(text, source=path.name)


# ---------------------------------------------------------------- 测量


class IcmpPinger:
    """Windows IcmpSendEcho。普通用户权限即可，不需要原始套接字，也不启动 ping.exe。

    只读回复缓冲区开头 12 字节（Address、Status、RoundTripTime），
    32 / 64 位的 ICMP_ECHO_REPLY 在这几个字段上布局相同。
    """

    REPLY_SIZE = 256
    PAYLOAD = b"RithmPulse-nodetest-0123456789ab"  # 32 字节，与 Windows ping 默认一样

    def __init__(self) -> None:
        import ctypes
        from ctypes import wintypes

        self._ctypes = ctypes
        lib = ctypes.WinDLL("iphlpapi.dll", use_last_error=True)
        lib.IcmpCreateFile.restype = wintypes.HANDLE
        lib.IcmpCreateFile.argtypes = []
        lib.IcmpSendEcho.restype = wintypes.DWORD
        lib.IcmpSendEcho.argtypes = [
            wintypes.HANDLE, wintypes.ULONG, ctypes.c_void_p, wintypes.WORD,
            ctypes.c_void_p, ctypes.c_void_p, wintypes.DWORD, wintypes.DWORD,
        ]
        lib.IcmpCloseHandle.restype = wintypes.BOOL
        lib.IcmpCloseHandle.argtypes = [wintypes.HANDLE]
        self._lib = lib
        handle = lib.IcmpCreateFile()
        if not handle or handle == ctypes.c_void_p(-1).value:
            raise OSError(ctypes.get_last_error(), "IcmpCreateFile failed")
        self._handle = handle
        self._payload = ctypes.create_string_buffer(self.PAYLOAD, len(self.PAYLOAD))
        self._reply = ctypes.create_string_buffer(self.REPLY_SIZE)

    def ping(self, ip: str, timeout_ms: int) -> float | None:
        """一次 echo。返回往返毫秒数（系统给整数毫秒），超时或不可达返回 None。"""
        addr = struct.unpack("<I", socket.inet_aton(ip))[0]  # 网络字节序原样放进 ULONG
        count = self._lib.IcmpSendEcho(
            self._handle, addr, self._payload, len(self.PAYLOAD), None, self._reply, self.REPLY_SIZE, timeout_ms
        )
        if not count:
            return None
        _address, status, rtt = struct.unpack_from("<III", self._reply.raw, 0)
        return float(rtt) if status == 0 else None

    def close(self) -> None:
        if self._handle:
            self._lib.IcmpCloseHandle(self._handle)
            self._handle = None


def make_pinger():
    """拿不到 ICMP 接口（非 Windows、被策略禁用）时返回 None，测速改为仅 TCP。"""
    if os.name != "nt":
        return None
    try:
        return IcmpPinger()
    except (OSError, AttributeError):
        return None


def tcp_connect_ms(
    ip: str, port: int, timeout_ms: int, clock: Callable[[], float] = time.perf_counter
) -> tuple[float | None, str]:
    """一次 TCP 连接耗时（毫秒）。失败返回 (None, 原因)。连上立即关闭，不发送任何数据。"""
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.settimeout(timeout_ms / 1000.0)
    start = clock()
    try:
        sock.connect((ip, port))
        return (clock() - start) * 1000.0, ""
    except socket.timeout:
        return None, "超时"
    except ConnectionRefusedError:
        return None, "被拒绝"
    except OSError as exc:
        return None, exc.strerror or str(exc)
    finally:
        sock.close()


def resolve(host: str) -> str:
    """节点写成域名时先解析成 IPv4（只解析一次，DNS 时间不算进 TCP）。"""
    try:
        ipaddress.IPv4Address(host)
        return host
    except ValueError:
        pass
    infos = socket.getaddrinfo(host, None, socket.AF_INET, socket.SOCK_STREAM)
    return infos[0][4][0]


# ---------------------------------------------------------------- 结果与评分


@dataclass
class NodeResult:
    name: str
    host: str
    port: int
    ip: str = ""
    pings: list[float] = field(default_factory=list)
    ping_sent: int = 0
    tcp: list[float] = field(default_factory=list)
    tcp_sent: int = 0
    tcp_error: str = ""
    error: str = ""
    score: float = UNUSABLE
    basis: str = ""  # full / ping_blocked / tcp_only / none
    proxy: str = ""

    @property
    def avg_ping(self) -> float | None:
        return round(sum(self.pings) / len(self.pings), 1) if self.pings else None

    @property
    def min_ping(self) -> float | None:
        return round(min(self.pings), 1) if self.pings else None

    @property
    def max_ping(self) -> float | None:
        return round(max(self.pings), 1) if self.pings else None

    @property
    def loss(self) -> float:
        if not self.ping_sent:
            return 100.0
        return round((self.ping_sent - len(self.pings)) * 100.0 / self.ping_sent, 1)

    @property
    def tcp_avg(self) -> float | None:
        return round(sum(self.tcp) / len(self.tcp), 1) if self.tcp else None

    @property
    def tcp_min(self) -> float | None:
        return round(min(self.tcp), 1) if self.tcp else None

    @property
    def tcp_fail(self) -> float:
        if not self.tcp_sent:
            return 100.0
        return round((self.tcp_sent - len(self.tcp)) * 100.0 / self.tcp_sent, 1)


def script_score(avg_ping: float | None, loss: float, tcp_avg: float | None) -> float:
    """与 bat 脚本完全相同的评分。"""
    if avg_ping is None:
        return UNUSABLE
    score = float(avg_ping) + float(loss) * 20.0
    score += float(tcp_avg) * 0.10 if tcp_avg is not None else NO_TCP
    return round(score, 1)


def score_all(results: list[NodeResult], icmp_available: bool = True) -> str:
    """给每个节点打分，返回模式：full（有节点回 ping）或 tcp_only（ICMP 全部收不到）。"""
    any_ping = icmp_available and any(r.pings for r in results)
    mode = "full" if any_ping else "tcp_only"
    for r in results:
        if r.pings:
            r.score, r.basis = script_score(r.avg_ping, r.loss, r.tcp_avg), "full"
        elif r.tcp:
            if mode == "tcp_only":
                r.score, r.basis = round(r.tcp_avg + r.tcp_fail * 20.0, 1), "tcp_only"
            else:
                r.score, r.basis = round(PING_BLOCKED_BASE + r.tcp_avg, 1), "ping_blocked"
        else:
            r.score, r.basis = UNUSABLE, "none"
    return mode


def sort_results(results: list[NodeResult]) -> list[NodeResult]:
    """按评分升序；同分时保持节点列表原来的顺序（与 Sort-Object 一样是稳定排序）。"""
    return sorted(results, key=lambda r: r.score)


def _is_public(ip: str) -> bool:
    try:
        addr = ipaddress.IPv4Address(ip)
    except ValueError:
        return False
    return addr.is_global


FAKE_IP = ipaddress.IPv4Network("198.18.0.0/15")  # Clash / sing-box fake-ip 默认网段


def proxy_suspicion(r: NodeResult) -> str:
    """看起来像被代理 / TUN 截走时，返回一句原因；否则空字符串。

    - 解析到 198.18.0.0/15：Clash / sing-box 的 fake-ip。
    - 连公网服务器的 TCP 握手 < 2 ms：物理上不可能，握手是和本机代理完成的。
    - TCP 平均比最小 ping 还快一半以上（ping ≥ 10 ms 时）：TCP 被本机或近处的代理接住了。
    """
    try:
        if r.ip and ipaddress.IPv4Address(r.ip) in FAKE_IP:
            return f"{r.host} 解析到 {r.ip}（fake-ip 网段）"
    except ValueError:
        pass
    if r.tcp_min is not None and r.tcp_min < 2.0 and _is_public(r.ip or r.host):
        return f"TCP 连接只用了 {r.tcp_min:g} ms，远端服务器不可能这么快"
    if r.tcp_avg is not None and r.min_ping is not None and r.min_ping >= 10 and r.tcp_avg < r.min_ping * 0.5:
        return f"TCP {r.tcp_avg:g} ms 比 ping {r.min_ping:g} ms 快得多"
    return ""


@dataclass
class Report:
    results: list[NodeResult]
    mode: str
    when: str
    icmp_available: bool = True
    cancelled: bool = False
    config_source: str = ""
    config_warning: str = ""

    @property
    def best(self) -> NodeResult | None:
        usable = [r for r in self.results if r.score < UNUSABLE]
        return usable[0] if usable else None

    @property
    def proxy_suspects(self) -> list[NodeResult]:
        return [r for r in self.results if r.proxy]

    def reason(self) -> str:
        best = self.best
        if best is None:
            return "没有可用节点。请检查网络、代理或防火墙。"
        if best.basis == "full":
            tcp = f"{best.tcp_avg:g} ms" if best.tcp_avg is not None else "连不上"
            text = f"平均 ping {best.avg_ping:g} ms，丢包 {fmt_pct(best.loss)}，TCP {best.port} 平均 {tcp}，评分 {best.score:g}"
            if best.tcp_avg is None:
                text += "（TCP 连不上，这个推荐不可靠）"
            return text
        if best.basis == "tcp_only":
            return (f"ICMP 收不到回复，只按 TCP 评分：TCP {best.port} 平均 {best.tcp_avg:g} ms，"
                    f"失败 {fmt_pct(best.tcp_fail)}，评分 {best.score:g}")
        return f"ping 不通，按 TCP {best.port} 平均 {best.tcp_avg:g} ms 排序，评分 {best.score:g}"

    def notes(self) -> list[str]:
        out: list[str] = []
        if self.cancelled:
            out.append("测速已取消，结果不完整")
        if self.config_warning:
            out.append(self.config_warning)
        if self.mode == "tcp_only":
            if not self.icmp_available:
                out.append("系统的 ICMP 接口不可用，只按 TCP 评分（评分 = TCP 平均 + TCP 失败% × 20）")
            else:
                out.append("所有节点都收不到 ICMP 回复（可能被防火墙或代理拦截），只按 TCP 评分"
                           "（评分 = TCP 平均 + TCP 失败% × 20），与脚本的评分不能直接比较")
        elif any(r.basis == "ping_blocked" for r in self.results):
            names = "、".join(r.name for r in self.results if r.basis == "ping_blocked")
            out.append(f"{names} ping 不通但 TCP 能连，排在 ping 得通的节点之后（评分 = 5000 + TCP 平均）")
        suspects = self.proxy_suspects
        if suspects:
            detail = "；".join(f"{r.name}：{r.proxy}" for r in suspects)
            out.append(f"{PROXY_NOTE}：{detail}。代理的 TUN / fake-ip 模式下 TCP 先连到本机代理，"
                       "测到的不是到节点的真实时间；请关掉 TUN 或把这些 IP 设为直连后再测")
        return out

    def summary(self) -> dict:
        best = self.best
        return {
            "when": self.when,
            "mode": self.mode,
            "cancelled": self.cancelled,
            "best": best.name if best else "",
            "best_host": best.host if best else "",
            "reason": self.reason(),
            "proxy": bool(self.proxy_suspects),
            "rows": [
                {"name": r.name, "host": r.host, "avg": r.avg_ping, "loss": r.loss, "tcp": r.tcp_avg, "score": r.score}
                for r in self.results
            ],
        }


def fmt_pct(value: float) -> str:
    return f"{value:g}%"


def fmt_ms(value: float | None) -> str:
    return "—" if value is None else f"{value:g}"


def fmt_score(r: NodeResult) -> str:
    return "不可用" if r.score >= UNUSABLE else f"{r.score:g}"


# ---------------------------------------------------------------- 运行


class Cancelled(Exception):
    pass


def run(
    config: Config,
    progress: Callable[[int, NodeResult, str], None] | None = None,
    cancel: threading.Event | None = None,
    pinger=None,
    connect: Callable[[str, int, int], tuple[float | None, str]] = tcp_connect_ms,
    resolver: Callable[[str], str] = resolve,
    gap: float = 0.1,
    now: Callable[[], datetime] = datetime.now,
) -> Report:
    """逐个节点测，和脚本一样串行（并发会互相影响）。cancel 被置位时尽快返回已测部分。"""
    cancel = cancel or threading.Event()
    progress = progress or (lambda *_: None)
    results = [NodeResult(n.name, n.host, n.port) for n in config.nodes]
    icmp = pinger is not None
    cancelled = False
    try:
        for index, r in enumerate(results):
            if cancel.is_set():
                raise Cancelled
            progress(index, r, "解析")
            try:
                r.ip = resolver(r.host)
            except OSError as exc:
                r.error = f"解析失败：{exc.strerror or exc}"
                progress(index, r, "失败")
                continue
            for i in range(config.ping_count if icmp else 0):
                if cancel.is_set():
                    raise Cancelled
                progress(index, r, f"ping {i + 1}/{config.ping_count}")
                rtt = pinger.ping(r.ip, min(config.timeout_ms, PING_TIMEOUT_MS))
                r.ping_sent += 1
                if rtt is not None:
                    r.pings.append(rtt)
                if gap and cancel.wait(gap):
                    raise Cancelled
            for i in range(config.tcp_count):
                if cancel.is_set():
                    raise Cancelled
                progress(index, r, f"TCP {i + 1}/{config.tcp_count}")
                ms, err = connect(r.ip, r.port, config.timeout_ms)
                r.tcp_sent += 1
                if ms is None:
                    r.tcp_error = err
                else:
                    r.tcp.append(ms)
            r.proxy = proxy_suspicion(r)
            progress(index, r, "完成")
    except Cancelled:
        cancelled = True
    for r in results:
        if not r.proxy:
            r.proxy = proxy_suspicion(r)
    mode = score_all(results, icmp)
    report = Report(
        sort_results(results), mode, now().strftime("%Y-%m-%d %H:%M:%S"), icmp, cancelled,
        config.source, config.warning,
    )
    return report


# ---------------------------------------------------------------- 上次结果


def last_path() -> Path:
    return config_path().with_name("nodetest.json")


def save_last(report: Report) -> None:
    path = last_path()
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(report.summary(), ensure_ascii=False), encoding="utf-8")
        os.replace(tmp, path)
    except OSError:
        pass


def load_last() -> dict | None:
    try:
        data = json.loads(last_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) and isinstance(data.get("when"), str) else None


def last_text(data: dict | None) -> str:
    """详情页“上次节点测速”一栏。"""
    if not data:
        return "还没测过（按“节点测速”或 Ctrl+T）"
    when = data.get("when", "")[5:16]
    if data.get("best"):
        head = f"推荐 {data['best']}（{data.get('best_host', '')}）· {when}"
    else:
        head = f"没有可用节点 · {when}"
    lines = [head, str(data.get("reason") or "")]
    if data.get("proxy"):
        lines.append(PROXY_NOTE)
    if data.get("cancelled"):
        lines.append("（测速中途取消）")
    return "\n".join(x for x in lines if x)

