"""1.0.7–1.0.11：dxFeed 服务器测速（TCP + TLS 握手计时，中位数抗尖峰，1-RTT 跨协议同口径排名）。"""
import socket
import threading
from datetime import datetime

import dxfeed_nodes
import dxfeedtest
import nodetest
from dxfeedtest import DxNode, DxResult

NOW = lambda: datetime(2026, 11, 5, 9, 30, 0)  # noqa: E731
DNS = {"get-prod-dxlink-rt.dxfeed.com": "198.51.100.1", "get-prod-ipf.dxfeed.com": "198.51.100.2",
       "authdxfeed.volumetricatrading.com": "198.51.100.3", "trading-dxfeed.thetradingpit.com": "198.51.100.4"}


def _resolver(dns):
    def resolve(host):
        if host[0].isdigit():
            return host
        if host not in dns:
            raise OSError(11001, "主机不存在")
        return dns[host]
    return resolve


def _run(tls_table, tcp_table=None, dns=DNS, **kw):
    tcp_table = tcp_table or {}

    def tls(ip, port, name):
        return tls_table.get(ip, (None, None, "超时"))

    def connect(ip, port, timeout_ms):
        v = tcp_table.get(ip)
        return (v, "") if v is not None else (None, "超时")

    return dxfeedtest.run(resolver=_resolver(dns), tls=tls, connect=connect, now=NOW, **kw)


def test_builtin_nodes_are_compiled_in():
    nodes = dxfeedtest.builtin_nodes()
    hosts = {(n.host, n.port, n.method) for n in nodes}
    assert ("get-prod-dxlink-rt.dxfeed.com", 443, "tls") in hosts
    assert ("trading-dxfeed.thetradingpit.com", 443, "tls") in hosts
    assert ("54.93.62.212", 6450, "tcp") in hosts
    assert {n.kind for n in nodes} == {"market", "info", "auth"}
    assert "*.dxfeed.com" in dxfeed_nodes.DIRECT_HINT


def test_scoring_and_recommendation():
    rep = _run({"198.51.100.1": (200.0, 500.0, ""), "198.51.100.4": (150.0, 380.0, ""),
                "198.51.100.2": (100.0, 300.0, ""), "198.51.100.3": (100.0, 300.0, "")})
    names = [r.name for r in rep.results]
    assert names[:3] == ["TTP HTTPS", "dxLink RT", "TTP FRA 6450"] and set(names[3:]) == {"IPF", "Auth"}
    best = rep.best
    assert best.name == "TTP HTTPS" and best.score == 380.0
    assert "TLS 握手中位 380 ms（TCP 150 ms）" in rep.reason()
    six = next(r for r in rep.results if r.port == 6450)
    assert six.score == dxfeedtest.UNUSABLE and dxfeedtest.fmt_score(six) == "不可用"
    s = rep.summary()
    assert s["best"] == "TTP HTTPS" and s["best_host"] == "trading-dxfeed.thetradingpit.com:443"
    assert s["when"] == "2026-11-05 09:30:00" and len(s["rows"]) == 5


def test_median_rejects_cold_start_spike_and_reports_jitter():
    """1.0.11：单次冷启动尖峰不拉偏评分，同时展示波动。"""
    samples = iter([(450.0, 900.0, ""), (150.0, 380.0, ""), (155.0, 390.0, "")])

    def tls(ip, port, name):
        if ip == "198.51.100.4":
            return next(samples)
        return (200.0, 500.0, "")

    rep = dxfeedtest.run(resolver=_resolver(DNS), tls=tls, connect=lambda *a: (None, "超时"), now=NOW)
    ttp = next(r for r in rep.results if r.name == "TTP HTTPS")
    assert ttp.tls_med == 390.0 and ttp.tls_jitter == 520.0
    assert rep.best is ttp
    cells = dxfeedtest.row_cells(ttp, rep.best)
    assert "波动 520 ms" in cells[8]


def test_partial_failure_and_tls_reset():
    seq = iter([(200.0, 400.0, ""), (200.0, None, "TLS 超时"), (200.0, 400.0, "")])
    r = DxResult(DxNode("x", "h", 443, "tls", "market"))
    for tcp_ms, tls_ms, _ in seq:
        r.tls_sent += 1
        r.tcp_sent += 1
        r.tcp.append(tcp_ms)
        if tls_ms is not None:
            r.tls.append(tls_ms)
    assert r.tls_fail == 33.3 and dxfeedtest.score(r) == round(400 + 33.3 * 20, 1)
    rep = _run({"198.51.100.1": (180.0, None, "TLS 被对端重置")})
    dx = next(r for r in rep.results if r.name == "dxLink RT")
    assert dx.score == dxfeedtest.NO_TLS + 180.0 and dxfeedtest.fmt_score(dx) == "不推荐" and not dx.eligible
    assert rep.best is None and rep.reason().startswith("没有可用的 dxFeed 行情口")
    notes = " | ".join(rep.notes())
    assert "TCP 能连但 TLS 握手没完成（TLS 被对端重置）" in notes
    assert "Auth 连不上" in notes


def test_tcp_only_6450_apples_to_apples_1rtt_and_proxy():
    """1.0.11：6450 被代理接住时不参与推荐；直连时与 443 按 1-RTT TCP 中位数同口径比较。"""
    rep = _run({"198.51.100.1": (200.0, 500.0, "")}, {"54.93.62.212": 1.1})
    six = next(r for r in rep.results if r.port == 6450)
    assert six.proxy and not six.eligible
    assert rep.best.name == "dxLink RT"
    assert any("只测 TCP" in n for n in rep.notes())
    rep = _run({"198.51.100.1": (200.0, 500.0, "")}, {"54.93.62.212": 230.0})
    assert rep.best.name == "dxLink RT" and "按 1-RTT TCP 中位数同口径比较" in rep.reason()
    rep = _run({"198.51.100.1": (250.0, 550.0, "")}, {"54.93.62.212": 180.0})
    assert rep.best.port == 6450 and "按 1-RTT TCP 中位数同口径比较" in rep.reason()


def test_mixed_methods_requires_direct_tls_and_tcp():
    """443 全代理 + 6450 直连：不触发 1-RTT 同口径文案；直连 tls+tcp 才触发。"""
    tls = DxResult(DxNode("dx", "h", 443, "tls", "market"), ip="198.18.0.9",
                   tcp=[1.0], tls=[380.0], tcp_sent=1, tls_sent=1, proxy="fake-ip")
    tcp = DxResult(DxNode("six", "54.93.62.212", 6450, "tcp", "market"),
                   tcp=[180.0], tcp_sent=1)
    for r in (tls, tcp):
        r.score = dxfeedtest.score(r)
    assert tls.eligible and tcp.eligible
    assert not dxfeedtest._mixed_market_methods([tls, tcp])
    rep = dxfeedtest.DxReport([tls, tcp], "2026-11-05 09:30:00")
    assert "1-RTT" not in rep.reason()
    tls.proxy = ""
    assert dxfeedtest._mixed_market_methods([tls, tcp])
    assert "按 1-RTT TCP 中位数同口径比较" in rep.reason()


def test_fake_ip_is_flagged_but_tls_still_counts():
    dns = dict(DNS, **{"get-prod-dxlink-rt.dxfeed.com": "198.18.0.9"})
    rep = _run({"198.18.0.9": (0.4, 369.0, "")}, dns=dns)
    dx = next(r for r in rep.results if r.name == "dxLink RT")
    assert "fake-ip" in dx.proxy and dx.eligible and rep.best is dx
    assert rep.fake_ip_hosts == ["get-prod-dxlink-rt.dxfeed.com"]
    notes = " | ".join(rep.notes())
    assert "198.18.0.0/15" in notes and "*.dxfeed.com" in notes
    cells = dxfeedtest.row_cells(dx, rep.best, show_ip=True)
    assert len(cells) == 9 and cells[1].endswith("→ 198.18.0.9") and cells[6] == "TLS 369 ms"
    assert cells[8].startswith("推荐")


def test_tcp_much_faster_than_tls_is_proxy_hint():
    r = DxResult(DxNode("x", "h", 443, "tls", "market"), ip="203.0.113.5", tcp=[7.0], tls=[384.0],
                 tcp_sent=1, tls_sent=1)
    assert "TCP 握手停在本机代理" in dxfeedtest.proxy_suspicion(r)
    r = DxResult(DxNode("x", "h", 443, "tls", "market"), ip="203.0.113.5", tcp=[180.0], tls=[380.0],
                 tcp_sent=1, tls_sent=1)
    assert dxfeedtest.proxy_suspicion(r) == ""


def test_dns_failure_and_cancel():
    dns = {k: v for k, v in DNS.items() if "ipf" not in k}
    rep = _run({}, dns=dns)
    ipf = next(r for r in rep.results if r.name == "IPF")
    assert ipf.error.startswith("DNS 解析失败") and ipf.score == dxfeedtest.UNUSABLE
    cancel = threading.Event()
    cancel.set()
    rep = _run({}, cancel=cancel)
    assert rep.cancelled and rep.best is None and "测速已取消" in rep.notes()[0]


def test_progress_is_reported():
    seen = []
    _run({"198.51.100.1": (200.0, 500.0, "")}, progress=lambda n, t, s: seen.append((n, t)))
    assert seen and seen[-1][0] == seen[-1][1] == 5 + 5


def test_real_tls_against_closing_server_fails_cleanly():
    srv = socket.socket()
    srv.bind(("127.0.0.1", 0))
    srv.listen(4)
    port = srv.getsockname()[1]

    def serve():
        for _ in range(1):
            try:
                c, _ = srv.accept()
                c.close()
            except OSError:
                return

    t = threading.Thread(target=serve, daemon=True)
    t.start()
    try:
        tcp_ms, tls_ms, err = dxfeedtest.tls_connect_ms("127.0.0.1", port, "localhost", 2000, 3000)
    finally:
        srv.close()
    assert tcp_ms is not None and tls_ms is None and err
    tcp_ms, tls_ms, err = dxfeedtest.tls_connect_ms("127.0.0.1", port, "localhost", 2000, 3000)
    assert tcp_ms is None and tls_ms is None and err


def test_last_result_keeps_all_three_sections():
    rep = _run({"198.51.100.1": (200.0, 500.0, "")})
    data = nodetest.merge_last(None, dxfeed=rep)
    assert data["dxfeed"]["best"] == "dxLink RT"
    text = nodetest.last_text(data)
    assert "dxFeed 推荐 dxLink RT（get-prod-dxlink-rt.dxfeed.com:443）" in text
    nodetest.save_last(dxfeed=rep)
    loaded = nodetest.load_last()
    assert loaded["dxfeed"]["best"] == "dxLink RT"
    atas = nodetest.Report([], "ping", "2026-11-05 09:40:00")
    merged = nodetest.merge_last(loaded, atas)
    assert merged["dxfeed"]["best"] == "dxLink RT"
    none = nodetest.merge_last(None, dxfeed=_run({}))
    assert "dxFeed：没有可用的行情口" in nodetest.last_text(none)
