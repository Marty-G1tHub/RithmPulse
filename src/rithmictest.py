"""Rithmic 网关测速（1.0.5 起；1.0.11 改中位数评分 + 抖动显示 + 快速/完整双模式）。

地址来自 rithmic_nodes.py（由 tools/gen_rithmic_nodes.py 从 connection_params 文件生成，编进 exe）。
1.0.11：
- 网关评分改用 broker 的 TCP 中位数（tcp_med + tcp_fail × 20），避免单次冷启动尖峰拉偏排序；同时展示抖动。
- 支持 brokers_only 快速模式（默认测速窗仅测 15 个网关服务器，约 2 秒完成）；勾选“测全部地址”才测全部 77 个端点。
- 区分 Summary 聚合行情与非聚合逐笔（如 Colo 75 vs Colo 75 Summary）。
只读建议，不改 ATAS 的任何设置。
"""
from __future__ import annotations

import ipaddress
import statistics
import threading
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from dataclasses import dataclass
from datetime import datetime
from typing import Callable

import nodetest
import rithmic_nodes
from nodetest import NodeResult

WORKERS = 12
TCP_COUNT = 3
PING_COUNT = 4
TIMEOUT_MS = 1500
UNUSABLE = nodetest.UNUSABLE

ROLE_NAMES = {"broker": "网关服务器", "domain": "域名服务器", "license": "许可服务器", "logger": "日志服务器",
              "locate": "定位服务器"}


@dataclass(frozen=True)
class Endpoint:
    host: str
    port: int
    roles: tuple[str, ...]


@dataclass(frozen=True)
class Gateway:
    name: str
    domain: str
    md_login: str
    endpoints: tuple[Endpoint, ...]

    @property
    def broker(self) -> Endpoint | None:
        return next((e for e in self.endpoints if "broker" in e.roles), None)


def builtin_gateways() -> list[Gateway]:
    return [
        Gateway(name, domain, md, tuple(Endpoint(h, p, tuple(roles)) for h, p, roles in eps))
        for name, domain, md, eps in rithmic_nodes.GATEWAYS
    ]


def unique_targets(gateways: list[Gateway], brokers_only: bool = False) -> list[tuple[str, int]]:
    seen: dict[tuple[str, int], None] = {}
    for g in gateways:
        eps = [g.broker] if (brokers_only and g.broker is not None) else list(g.endpoints)
        for e in eps:
            if e is not None:
                seen.setdefault((e.host, e.port), None)
    return list(seen)


# ---------------------------------------------------------------- 结果


@dataclass
class GatewayResult:
    gateway: Gateway
    endpoints: list[tuple[Endpoint, NodeResult]]
    score: float = UNUSABLE

    @property
    def name(self) -> str:
        return self.gateway.name

    @property
    def broker(self) -> NodeResult | None:
        for e, r in self.endpoints:
            if "broker" in e.roles:
                return r
        return None

    @property
    def reachable(self) -> int:
        return sum(1 for _, r in self.endpoints if r.tcp)

    @property
    def tested(self) -> int:
        return sum(1 for _, r in self.endpoints if r.tcp_sent or r.error)

    @property
    def total(self) -> int:
        return len(self.endpoints)

    @property
    def dns_failed(self) -> list[NodeResult]:
        return [r for _, r in self.endpoints if r.error]

    @property
    def fastest(self) -> float | None:
        values = [r.tcp_med for _, r in self.endpoints if r.tcp]
        return min(values) if values else None

    @property
    def median(self) -> float | None:
        values = [r.tcp_med for _, r in self.endpoints if r.tcp]
        return round(statistics.median(values), 1) if values else None

    @property
    def proxy(self) -> list[NodeResult]:
        return [r for _, r in self.endpoints if r.proxy]

    @property
    def feed_mode(self) -> str:
        """区分 Summary 聚合与非聚合逐笔，方便 Colo 75 并列时分辨。"""
        if "summary" in self.gateway.name.lower() or "_sum" in (self.gateway.md_login or "").lower():
            return "聚合行情"
        if "colo 75" in self.gateway.name.lower():
            return "非聚合逐笔"
        return ""


def gateway_score(broker: NodeResult | None) -> float:
    if broker is None or not broker.tcp or broker.tcp_med is None:
        return UNUSABLE
    return round(broker.tcp_med + broker.tcp_fail * 20.0, 1)


@dataclass
class RithmicReport:
    gateways: list[GatewayResult]
    when: str
    icmp: bool = False
    cancelled: bool = False
    targets: int = 0
    hosts: int = 0
    brokers_only: bool = False

    @property
    def best(self) -> GatewayResult | None:
        usable = [g for g in self.gateways if g.score < UNUSABLE]
        return usable[0] if usable else None

    def _all(self) -> dict[tuple[str, int], NodeResult]:
        out: dict[tuple[str, int], NodeResult] = {}
        for g in self.gateways:
            for e, r in g.endpoints:
                out.setdefault((e.host, e.port), r)
        return out

    @property
    def fake_ip_hosts(self) -> list[str]:
        hosts: dict[str, None] = {}
        for r in self._all().values():
            if r.ip and _in_fake(r.ip):
                hosts.setdefault(r.host, None)
        return list(hosts)

    @property
    def dns_failed_hosts(self) -> list[str]:
        hosts: dict[str, None] = {}
        for r in self._all().values():
            if r.error:
                hosts.setdefault(r.host, None)
        return list(hosts)

    @property
    def proxy_suspects(self) -> list[NodeResult]:
        return [r for r in self._all().values() if r.proxy]

    def reason(self) -> str:
        best = self.best
        if best is None:
            return "没有可用的 Rithmic 网关：所有网关服务器都连不上。请检查网络、代理或防火墙。"
        b = best.broker
        jitter = f"，波动 {b.tcp_jitter:g} ms" if b.tcp_jitter is not None and b.tcp_jitter >= 1 else ""
        if self.brokers_only:
            scope = "快速模式（仅测网关服务器）"
        else:
            scope = f"全部地址可达 {best.reachable}/{best.total}"
        text = (f"网关服务器 {b.host}:{b.port} TCP 中位 {b.tcp_med:g} ms{jitter}，失败 {nodetest.fmt_pct(b.tcp_fail)}，"
                f"评分 {best.score:g}；{scope}")
        if b.avg_ping is not None:
            text += f"；ping {b.avg_ping:g} ms"
        return text

    def notes(self) -> list[str]:
        out: list[str] = []
        if self.cancelled:
            out.append("测速已取消，Rithmic 结果不完整")
        fake = self.fake_ip_hosts
        if fake:
            out.append(f"{nodetest.PROXY_NOTE}：{len(fake)} 个 Rithmic 域名解析到 198.18.0.0/15（代理的 fake-ip），"
                       "TCP 时间是到本机代理的，不是到 Rithmic 的。请关掉 TUN / fake-ip，"
                       "或把 *.rithmic.com、*.rithmic.net、*.theomne.com、*.theomne.net 设为直连后再测")
        other = [r for r in self.proxy_suspects if not (r.ip and _in_fake(r.ip))]
        if other:
            detail = "；".join(f"{r.host}：{r.proxy}" for r in other[:3])
            more = f" 等 {len(other)} 个" if len(other) > 3 else ""
            out.append(f"{nodetest.PROXY_NOTE}：{detail}{more}")
        failed = self.dns_failed_hosts
        if failed:
            more = f" 等 {len(failed)} 个" if len(failed) > 3 else ""
            out.append(f"DNS 解析失败：{'、'.join(failed[:3])}{more}")
        return out

    def summary(self) -> dict:
        best = self.best
        b = best.broker if best else None
        return {
            "when": self.when,
            "cancelled": self.cancelled,
            "brokers_only": self.brokers_only,
            "best": best.name if best else "",
            "best_host": f"{b.host}:{b.port}" if b else "",
            "reason": self.reason(),
            "proxy": bool(self.proxy_suspects),
            "fake_ip": len(self.fake_ip_hosts),
            "rows": [
                {"name": g.name, "score": g.score, "broker": g.broker.tcp_med if g.broker else None,
                 "jitter": g.broker.tcp_jitter if g.broker else None,
                 "reachable": g.reachable, "tested": g.tested, "total": g.total}
                for g in self.gateways
            ],
        }


def _in_fake(ip: str) -> bool:
    try:
        return ipaddress.IPv4Address(ip) in nodetest.FAKE_IP
    except ValueError:
        return False


def fmt_score(g: GatewayResult) -> str:
    return "不推荐" if g.score >= UNUSABLE else f"{g.score:g}"


# ---------------------------------------------------------------- 运行


def run(
    gateways: list[Gateway] | None = None,
    progress: Callable[[int, int, str], None] | None = None,
    cancel: threading.Event | None = None,
    connect: Callable[[str, int, int], tuple[float | None, str]] = nodetest.tcp_connect_ms,
    resolver: Callable[[str], str] = nodetest.resolve,
    make_pinger: Callable[[], object] | None = None,
    workers: int = WORKERS,
    tcp_count: int = TCP_COUNT,
    ping_count: int = PING_COUNT,
    timeout_ms: int = TIMEOUT_MS,
    now: Callable[[], datetime] = datetime.now,
    brokers_only: bool = False,
) -> RithmicReport:
    """并发测去重后的地址，按网关汇总。brokers_only=True 时只测每个网关的 broker 节点（约 2 秒完成）。"""
    gateways = list(gateways if gateways is not None else builtin_gateways())
    cancel = cancel or threading.Event()
    progress = progress or (lambda *_: None)
    workers = max(1, int(workers))
    all_targets = unique_targets(gateways, brokers_only=False)
    targets = unique_targets(gateways, brokers_only=brokers_only)
    hosts = list(dict.fromkeys(h for h, _ in targets))
    results = {t: NodeResult(t[0], t[0], t[1]) for t in all_targets}
    ips: dict[str, str] = {}
    dns_err: dict[str, str] = {}
    lock = threading.Lock()
    done = [0]
    total = len(hosts) + len(targets)
    local = threading.local()
    pingers: list = []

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

    def pinger():
        p = getattr(local, "pinger", False)
        if p is False:
            try:
                p = make_pinger() if make_pinger else None
            except Exception:  # noqa: BLE001 - ICMP 不可用就跳过
                p = None
            local.pinger = p
            if p is not None:
                with lock:
                    pingers.append(p)
        return p

    pinged: dict[str, tuple[list[float], int]] = {}

    def do_target(target: tuple[str, int]) -> None:
        host, port = target
        r = results[target]
        if host in dns_err:
            r.error = dns_err[host]
            step(f"{host} 解析失败")
            return
        r.ip = ips.get(host, "")
        if not r.ip:
            return
        p = pinger() if make_pinger else None
        if p is not None and not _in_fake(r.ip):
            with lock:
                claim = r.ip not in pinged
                if claim:
                    pinged[r.ip] = ([], 0)
            if claim:
                got: list[float] = []
                sent = 0
                for _ in range(ping_count):
                    if cancel.is_set():
                        break
                    rtt = p.ping(r.ip, min(timeout_ms, nodetest.PING_TIMEOUT_MS))
                    sent += 1
                    if rtt is not None:
                        got.append(rtt)
                with lock:
                    pinged[r.ip] = (got, sent)
        for _ in range(tcp_count):
            if cancel.is_set():
                return
            ms, err = connect(r.ip, port, timeout_ms)
            r.tcp_sent += 1
            if ms is None:
                r.tcp_error = err
            else:
                r.tcp.append(ms)
        step(f"TCP {host}:{port}")

    cancelled = False
    pool = ThreadPoolExecutor(max_workers=workers, thread_name_prefix="rithmictest")
    try:
        for fn, items in ((do_resolve, hosts), (do_target, targets)):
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
        for p in pingers:
            if hasattr(p, "close"):
                try:
                    p.close()
                except Exception:  # noqa: BLE001
                    pass

    for t in targets:
        r = results[t]
        if r.ip in pinged:
            got, sent = pinged[r.ip]
            r.pings, r.ping_sent = list(got), sent
        r.proxy = nodetest.proxy_suspicion(r)

    out = []
    for g in gateways:
        eps = [(e, results[(e.host, e.port)]) for e in g.endpoints]
        gr = GatewayResult(g, eps)
        gr.score = gateway_score(gr.broker)
        out.append(gr)
    out.sort(key=lambda g: g.score)  # 稳定排序：同分保持网关名顺序
    return RithmicReport(out, now().strftime("%Y-%m-%d %H:%M:%S"), make_pinger is not None, cancelled,
                         len(targets), len(hosts), brokers_only=brokers_only)
