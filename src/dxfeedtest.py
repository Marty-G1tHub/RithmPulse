"""dxFeed 服务器测速（1.0.7）：对内置的 dxFeed 地址测 DNS + TCP + TLS 握手。

地址在 dxfeed_nodes.py（编进 exe，不读外部配置）。只测握手：不发 HTTP 请求，不登录，不订阅 WebSocket / API。

做法：
- 每个域名只解析一次 DNS（IPv4），DNS 时间不算进 TCP / TLS。
- HTTPS 口（443）每次：TCP 握手 → TLS 握手（SNI = 主机名），记两个时间。TLS 时间从开始连接算到握手完成，
  与 curl 的 time_appconnect 一样，包含 TCP 那一段。只是计时，不校验证书（不交换任何数据）。
- 6450 口只测 TCP 握手。
- 有界并发：最多 WORKERS 个地址同时测；每个地址自己的几次是串行的；cancel 置位后不再开始新的连接。
- 评分（越低越好）：HTTPS 口 = TLS 平均 + TLS 失败率(%) × 20；6450 = TCP 平均 + TCP 失败率(%) × 20。
  TCP 能连但 TLS 全失败：NO_TLS + TCP 平均（不推荐）；全都连不上：不可用。
- 只在行情口（dxLink RT、TTP HTTPS、TTP FRA 6450）里推荐；合约表、登录口只显示。
- 代理 / TUN：解析到 198.18.0.0/15（fake-ip）、连公网 IP 的 TCP 握手 < 2 ms、或 TCP 远小于 TLS 时标出。
  这时 TCP 时间只到本机代理；TLS 握手要到真服务器，仍可参考。只测 TCP 的 6450 被标出时不参与推荐。
只读建议，不改 ATAS、代理或路由的任何设置。
"""
from __future__ import annotations

import ipaddress
import socket
import ssl
import threading
import time
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from dataclasses import dataclass, field
from datetime import datetime
from typing import Callable

import dxfeed_nodes
import nodetest

WORKERS = 6
TLS_COUNT = 3
TCP_COUNT = 3
CONNECT_TIMEOUT_MS = 6000  # 与 measure.cmd 的 curl --connect-timeout 6 一致
TLS_TIMEOUT_MS = 8000      # 与 curl --max-time 8 一致：从开始连接到 TLS 握手完成
TCP_TIMEOUT_MS = 3000      # 6450 只测 TCP；直连约 200–250 ms，经代理约 340–480 ms
UNUSABLE = nodetest.UNUSABLE
NO_TLS = 10000.0

KIND_NAMES = {"market": "行情口", "info": "合约表 · 非行情", "auth": "登录口 · 非行情"}


@dataclass(frozen=True)
class DxNode:
    name: str
    host: str
    port: int
    method: str  # tls / tcp
    kind: str    # market / info / auth
    note: str = ""


def builtin_nodes() -> list[DxNode]:
    return [DxNode(*row) for row in dxfeed_nodes.NODES]


@dataclass
class DxResult:
    node: DxNode
    ip: str = ""
    tcp: list[float] = field(default_factory=list)
    tcp_sent: int = 0
    tcp_error: str = ""
    tls: list[float] = field(default_factory=list)
    tls_sent: int = 0
    tls_error: str = ""
    error: str = ""
    score: float = UNUSABLE
    proxy: str = ""

    name = property(lambda self: self.node.name)
    host = property(lambda self: self.node.host)
    port = property(lambda self: self.node.port)

    @staticmethod
    def _avg(xs: list[float]) -> float | None:
        return round(sum(xs) / len(xs), 1) if xs else None

    @staticmethod
    def _fail(sent: int, got: int) -> float:
        return round((sent - got) * 100.0 / sent, 1) if sent else 100.0

    @property
    def tcp_avg(self) -> float | None:
        return self._avg(self.tcp)

    @property
    def tcp_min(self) -> float | None:
        return round(min(self.tcp), 1) if self.tcp else None

    @property
    def tls_avg(self) -> float | None:
        return self._avg(self.tls)

    @property
    def tcp_fail(self) -> float:
        return self._fail(self.tcp_sent, len(self.tcp))

    @property
    def tls_fail(self) -> float:
        return self._fail(self.tls_sent, len(self.tls))

    @property
    def sent(self) -> int:
        return self.tls_sent if self.node.method == "tls" else self.tcp_sent

    @property
    def fail(self) -> float:
        return self.tls_fail if self.node.method == "tls" else self.tcp_fail

    @property
    def eligible(self) -> bool:
        """能不能被推荐：行情口、测通了；只测 TCP 的口被代理接住时 TCP 时间没有意义。"""
        if self.node.kind != "market" or self.score >= NO_TLS:
            return False
        return not (self.node.method == "tcp" and self.proxy)


def score(r: DxResult) -> float:
    if r.node.method == "tls":
        if r.tls:
            return round(r.tls_avg + r.tls_fail * 20.0, 1)
        if r.tcp:
            return round(NO_TLS + r.tcp_avg, 1)
        return UNUSABLE
    if r.tcp:
        return round(r.tcp_avg + r.tcp_fail * 20.0, 1)
    return UNUSABLE


def in_fake(ip: str) -> bool:
    try:
        return ipaddress.IPv4Address(ip) in nodetest.FAKE_IP
    except ValueError:
        return False


def _is_public(ip: str) -> bool:
    try:
        return ipaddress.IPv4Address(ip).is_global
    except ValueError:
        return False


def proxy_suspicion(r: DxResult) -> str:
    if r.ip and in_fake(r.ip):
        return f"{r.host} 解析到 {r.ip}（fake-ip 网段）"
    if r.tcp_min is not None and r.tcp_min < 2.0 and _is_public(r.ip):
        return f"TCP 握手只用了 {r.tcp_min:g} ms，握手停在本机代理"
    if r.tcp_avg is not None and r.tls_avg is not None and r.tls_avg >= 50 and r.tcp_avg < r.tls_avg * 0.1:
        return f"TCP {r.tcp_avg:g} ms 远小于 TLS {r.tls_avg:g} ms，TCP 握手停在本机代理"
    return ""


# ---------------------------------------------------------------- 测量


def _context() -> ssl.SSLContext:
    # 只计时握手，不传任何数据，所以不校验证书：经 MITM 代理或证书链不全时也能测出握手时间
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    ctx.check_hostname = False
    ctx.verify_mode = ssl.CERT_NONE
    return ctx


def tls_connect_ms(
    ip: str, port: int, server_name: str,
    connect_timeout_ms: int = CONNECT_TIMEOUT_MS, timeout_ms: int = TLS_TIMEOUT_MS,
    clock: Callable[[], float] = time.perf_counter, context: ssl.SSLContext | None = None,
) -> tuple[float | None, float | None, str]:
    """一次 TCP + TLS 握手。返回 (TCP 毫秒, TLS 毫秒, 错误)。TLS 毫秒从开始连接算起。

    握手完成立即关闭，不发送应用数据。TCP 没连上时两个时间都是 None。
    """
    ctx = context or _context()
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.settimeout(connect_timeout_ms / 1000.0)
    start = clock()
    tcp_ms: float | None = None
    try:
        sock.connect((ip, port))
        tcp_ms = (clock() - start) * 1000.0
        left = timeout_ms / 1000.0 - (clock() - start)
        if left <= 0:
            return tcp_ms, None, "TLS 超时"
        sock.settimeout(left)
        tls = ctx.wrap_socket(sock, server_hostname=server_name, do_handshake_on_connect=False)
        sock = tls
        tls.do_handshake()
        return tcp_ms, (clock() - start) * 1000.0, ""
    except socket.timeout:
        return tcp_ms, None, "TLS 超时" if tcp_ms is not None else "超时"
    except ssl.SSLError as exc:
        return tcp_ms, None, f"TLS 失败：{exc.reason or exc}"
    except ConnectionRefusedError:
        return tcp_ms, None, "被拒绝"
    except ConnectionResetError:
        return tcp_ms, None, "TLS 被对端重置" if tcp_ms is not None else "连接被重置"
    except OSError as exc:
        msg = exc.strerror or str(exc)
        return tcp_ms, None, f"TLS 失败：{msg}" if tcp_ms is not None else msg
    finally:
        try:
            sock.close()
        except OSError:
            pass


# ---------------------------------------------------------------- 报告


@dataclass
class DxReport:
    results: list[DxResult]
    when: str
    cancelled: bool = False

    @property
    def best(self) -> DxResult | None:
        usable = [r for r in self.results if r.eligible]
        return min(usable, key=lambda r: r.score) if usable else None

    @property
    def proxy_suspects(self) -> list[DxResult]:
        return [r for r in self.results if r.proxy]

    @property
    def fake_ip_hosts(self) -> list[str]:
        return [r.host for r in self.results if r.ip and in_fake(r.ip)]

    def reason(self) -> str:
        b = self.best
        if b is None:
            return "没有可用的 dxFeed 行情口：dxLink、TTP HTTPS、TTP 6450 都没测通。请检查网络、代理或防火墙。"
        if b.node.method == "tls":
            text = (f"{b.host}:{b.port} TLS 握手平均 {b.tls_avg:g} ms（TCP {b.tcp_avg:g} ms），"
                    f"失败 {nodetest.fmt_pct(b.tls_fail)}，评分 {b.score:g}")
        else:
            text = f"{b.host}:{b.port} TCP 平均 {b.tcp_avg:g} ms，失败 {nodetest.fmt_pct(b.tcp_fail)}，评分 {b.score:g}"
        others = [r for r in self.results if r.node.kind == "market" and r is not b]
        if any(r.node.method != b.node.method and r.eligible for r in others):
            text += "；HTTPS 口按 TLS（约 2 个往返）评分，6450 按 TCP（1 个往返）评分"
        return text

    def notes(self) -> list[str]:
        out: list[str] = []
        if self.cancelled:
            out.append("测速已取消，dxFeed 结果不完整")
        fake = self.fake_ip_hosts
        if fake:
            hint = "、".join(dxfeed_nodes.DIRECT_HINT)
            out.append(f"{nodetest.PROXY_NOTE}：{len(fake)} 个 dxFeed 域名解析到 198.18.0.0/15（fake-ip），"
                       f"走的是代理。TLS 时间是经代理到服务器的，仍可比较；TCP 只到本机代理。要测直连，可把 {hint} 设为直连后再测")
        other = [r for r in self.proxy_suspects if not (r.ip and in_fake(r.ip))]
        if other:
            detail = "；".join(f"{r.name}：{r.proxy}" for r in other)
            out.append(f"{nodetest.PROXY_NOTE}：{detail}")
        for r in self.results:
            if r.node.method == "tcp" and r.proxy and r.node.kind == "market":
                out.append(f"{r.name} 只测 TCP，被代理接住时时间没有意义，不参与推荐")
            if r.error:
                out.append(f"{r.name}：{r.error}")
            elif r.node.method == "tls" and r.tcp and not r.tls:
                out.append(f"{r.name}：TCP 能连但 TLS 握手没完成（{r.tls_error or '失败'}），可能被中间设备重置")
            elif r.node.kind == "auth" and not r.tcp and r.tcp_sent:
                out.append(f"{r.name} 连不上：会影响 dxFeed 登录，不影响已连上的行情")
        return out

    def summary(self) -> dict:
        b = self.best
        return {
            "when": self.when,
            "cancelled": self.cancelled,
            "best": b.name if b else "",
            "best_host": f"{b.host}:{b.port}" if b else "",
            "reason": self.reason(),
            "proxy": bool(self.proxy_suspects),
            "fake_ip": len(self.fake_ip_hosts),
            "rows": [
                {"name": r.name, "host": f"{r.host}:{r.port}", "method": r.node.method, "score": r.score,
                 "tls": r.tls_avg, "tcp": r.tcp_avg, "fail": r.fail}
                for r in self.results
            ],
        }


def fmt_score(r: DxResult) -> str:
    if r.score >= UNUSABLE:
        return "不可用"
    if r.score >= NO_TLS:
        return "不推荐"
    return f"{r.score:g}"


def row_cells(r: DxResult, best: DxResult | None, show_ip: bool = False) -> list[str]:
    """测速窗口共用表格的 9 列：节点、地址、ping×3（不测，—）、失败率、TCP/TLS、评分、说明。"""
    addr = f"{r.host}:{r.port}"
    if show_ip and r.ip and r.ip != r.host:
        addr += f" → {r.ip}"
    if r.error:
        loss, main = "—", ("DNS 失败" if "DNS" in r.error else "—")
    elif not r.sent:
        loss, main = "—", "—"
    else:
        loss = f"失败 {nodetest.fmt_pct(r.fail)}" if r.fail else "0%"
        if r.node.method == "tls":
            main = f"TLS {r.tls_avg:g} ms" if r.tls else ("TLS 失败" if r.tcp else (r.tcp_error or "连不上"))
        else:
            main = f"TCP {r.tcp_avg:g} ms" if r.tcp else (r.tcp_error or "连不上")
    tail = []
    if r is best:
        tail.append("推荐")
    tail.append(KIND_NAMES.get(r.node.kind, r.node.kind))
    if r.node.method == "tls" and r.tcp:
        tail.append(f"TCP {r.tcp_avg:g} ms")
    if r.proxy:
        tail.append("⚠ 可能被代理")
    if r.error:
        tail.append(r.error)
    elif r.node.method == "tls" and r.tcp and not r.tls and r.tls_error:
        tail.append(r.tls_error)
    return [r.name, addr, "—", "—", "—", loss, main, fmt_score(r) if r.sent or r.error else "", " · ".join(tail)]


# ---------------------------------------------------------------- 运行


def run(
    nodes: list[DxNode] | None = None,
    progress: Callable[[int, int, str], None] | None = None,
    cancel: threading.Event | None = None,
    resolver: Callable[[str], str] = nodetest.resolve,
    connect: Callable[[str, int, int], tuple[float | None, str]] = nodetest.tcp_connect_ms,
    tls: Callable[..., tuple[float | None, float | None, str]] = tls_connect_ms,
    workers: int = WORKERS,
    tls_count: int = TLS_COUNT,
    tcp_count: int = TCP_COUNT,
    now: Callable[[], datetime] = datetime.now,
) -> DxReport:
    """并发测每个地址。progress(已完成, 总数, 说明) 从工作线程里调用。"""
    nodes = list(nodes if nodes is not None else builtin_nodes())
    cancel = cancel or threading.Event()
    progress = progress or (lambda *_: None)
    workers = max(1, int(workers))
    results = [DxResult(n) for n in nodes]
    ips: dict[str, str] = {}
    dns_err: dict[str, str] = {}
    lock = threading.Lock()
    done = [0]
    hosts = list(dict.fromkeys(n.host for n in nodes))
    total = len(hosts) + len(results)

    def step(text: str) -> None:
        with lock:
            done[0] += 1
            n = done[0]
        progress(n, total, text)

    def do_resolve(host: str) -> None:
        if cancel.is_set():
            return
        try:
            ip = resolver(host)
            with lock:
                ips[host] = ip
        except (OSError, UnicodeError) as exc:
            with lock:
                dns_err[host] = f"DNS 解析失败：{getattr(exc, 'strerror', None) or exc}"
        step(f"解析 {host}")

    def do_target(r: DxResult) -> None:
        n = r.node
        if n.host in dns_err:
            r.error = dns_err[n.host]
            step(f"{n.name} 解析失败")
            return
        r.ip = ips.get(n.host, "")
        if not r.ip:
            return
        if n.method == "tls":
            for _ in range(tls_count):
                if cancel.is_set():
                    return
                tcp_ms, tls_ms, err = tls(r.ip, n.port, n.host)
                r.tls_sent += 1
                if tcp_ms is not None:
                    r.tcp.append(tcp_ms)
                    r.tcp_sent += 1
                else:
                    r.tcp_sent += 1
                    r.tcp_error = err
                if tls_ms is None:
                    r.tls_error = err
                else:
                    r.tls.append(tls_ms)
        else:
            for _ in range(tcp_count):
                if cancel.is_set():
                    return
                ms, err = connect(r.ip, n.port, TCP_TIMEOUT_MS)
                r.tcp_sent += 1
                if ms is None:
                    r.tcp_error = err
                else:
                    r.tcp.append(ms)
        step(f"{n.name} {n.host}:{n.port}")

    cancelled = False
    pool = ThreadPoolExecutor(max_workers=workers, thread_name_prefix="dxfeedtest")
    try:
        for fn, items in ((do_resolve, hosts), (do_target, results)):
            pending = set()
            it = iter(items)
            while True:
                while len(pending) < workers and not cancel.is_set():
                    item = next(it, None)
                    if item is None:
                        break
                    pending.add(pool.submit(fn, item))
                if not pending:
                    break
                finished, pending = wait(pending, timeout=0.2, return_when=FIRST_COMPLETED)
                for f in finished:
                    f.result()
            if cancel.is_set():
                cancelled = True
                break
    finally:
        pool.shutdown(wait=True)

    for r in results:
        r.proxy = proxy_suspicion(r)
        r.score = score(r)
    # 行情口在前按评分排；合约表、登录口在后，保持内置顺序
    results.sort(key=lambda r: (r.node.kind != "market", r.score if r.node.kind == "market" else 0))
    return DxReport(results, now().strftime("%Y-%m-%d %H:%M:%S"), cancelled)
