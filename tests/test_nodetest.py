"""1.0.4 节点测速：评分与脚本一致、排序、ICMP 被拦截时的处理、代理/TUN 判断、nodes.json 解析。"""
import json
import socket
import threading

import pytest

import nodetest
from nodetest import Config, Node, NodeResult


class FakePinger:
    def __init__(self, table):
        self.table = {ip: list(v) for ip, v in table.items()}
        self.calls = []

    def ping(self, ip, timeout_ms):
        self.calls.append((ip, timeout_ms))
        seq = self.table.get(ip) or [None]
        return seq.pop(0) if len(seq) > 1 else seq[0]


def fake_connect(table):
    def connect(ip, port, timeout_ms):
        value = table.get(ip)
        return (value, "") if value is not None else (None, "超时")
    return connect


NODES = [Node("F2", "51.178.130.10"), Node("E2", "142.132.201.231"), Node("R2", "65.21.32.251"),
         Node("T2", "135.181.115.236")]


def run(pings, tcp, nodes=NODES, **kw):
    cfg = Config(list(nodes))
    pinger = FakePinger(pings) if pings is not None else None
    return nodetest.run(cfg, pinger=pinger, connect=fake_connect(tcp), resolver=lambda h: h, gap=0, **kw)


def test_script_score_formula():
    assert nodetest.script_score(20.0, 0.0, 30.0) == 23.0
    assert nodetest.script_score(20.0, 10.0, 30.0) == 223.0  # 丢包 10% × 20
    assert nodetest.script_score(20.0, 0.0, None) == 10020.0  # TCP 全失败 +10000
    assert nodetest.script_score(None, 100.0, 30.0) == nodetest.UNUSABLE


def test_full_run_sorts_and_recommends_like_script():
    pings = {"51.178.130.10": [20.0], "142.132.201.231": [30.0], "65.21.32.251": [10.0, None],
             "135.181.115.236": [15.0]}
    tcp = {"51.178.130.10": 21.0, "142.132.201.231": 31.0, "65.21.32.251": 11.0}
    report = run(pings, tcp)
    names = [r.name for r in report.results]
    # R2：ping 10，丢包 90%（只有第一个回）→ 10 + 1800 + 1.1；T2：没有 TCP → +10000
    assert names == ["F2", "E2", "R2", "T2"]
    f2 = report.results[0]
    assert (f2.avg_ping, f2.min_ping, f2.max_ping, f2.loss, f2.tcp_avg, f2.score) == (20.0, 20.0, 20.0, 0.0, 21.0, 22.1)
    assert report.results[2].loss == 90.0 and report.results[2].score == 1811.1
    assert report.results[3].score == 10015.0
    assert report.mode == "full" and report.best.name == "F2"
    assert report.reason() == "平均 ping 20 ms，丢包 0%，TCP 6450 平均 21 ms，评分 22.1"
    assert report.notes() == []


def test_ping_counts_and_timeouts():
    pinger = FakePinger({"1.1.1.1": [12.0]})
    cfg = Config([Node("A", "1.1.1.1")], ping_count=10, tcp_count=3, timeout_ms=1500)
    calls = []

    def connect(ip, port, timeout):
        calls.append((ip, port, timeout))
        return 30.0, ""

    report = nodetest.run(cfg, pinger=pinger, connect=connect, resolver=lambda h: h, gap=0)
    assert len(pinger.calls) == 10 and all(t == nodetest.PING_TIMEOUT_MS for _, t in pinger.calls)
    assert calls == [("1.1.1.1", 6450, 1500)] * 3
    assert report.results[0].ping_sent == 10 and report.results[0].tcp_sent == 3


def test_icmp_blocked_everywhere_scores_on_tcp_only():
    tcp = {"51.178.130.10": 25.0, "142.132.201.231": 18.0, "65.21.32.251": None, "135.181.115.236": 40.0}
    report = run({}, tcp)  # 有 ICMP 接口，但谁都不回
    assert report.mode == "tcp_only"
    assert [r.name for r in report.results] == ["E2", "F2", "T2", "R2"]
    assert report.results[0].score == 18.0 and report.results[0].basis == "tcp_only"
    assert report.results[-1].score == nodetest.UNUSABLE
    assert report.best.name == "E2"
    assert report.reason().startswith("ICMP 收不到回复，只按 TCP 评分")
    assert any("收不到 ICMP 回复" in n for n in report.notes())


def test_icmp_api_unavailable_scores_on_tcp_only():
    report = run(None, {"51.178.130.10": 25.0})
    assert report.mode == "tcp_only" and not report.icmp_available
    assert report.results[0].ping_sent == 0 and report.best.name == "F2"
    assert any("ICMP 接口不可用" in n for n in report.notes())


def test_one_node_ping_blocked_ranks_between():
    pings = {"51.178.130.10": [80.0], "65.21.32.251": [20.0]}
    tcp = {"51.178.130.10": 81.0, "142.132.201.231": 5.0, "65.21.32.251": None}
    report = run(pings, tcp, nodes=NODES[:3])
    order = [(r.name, r.basis, r.score) for r in report.results]
    assert order == [("F2", "full", 88.1), ("E2", "ping_blocked", 5005.0), ("R2", "full", 10020.0)]
    assert any("E2 ping 不通但 TCP 能连" in n for n in report.notes())


def test_nothing_usable():
    report = run({}, {})
    assert report.best is None
    assert report.reason().startswith("没有可用节点")
    assert all(nodetest.fmt_score(r) == "不可用" for r in report.results)


def test_stable_sort_on_ties():
    rs = [NodeResult("A", "1", 6450), NodeResult("B", "2", 6450), NodeResult("C", "3", 6450)]
    for r, s in zip(rs, (5.0, 1.0, 5.0), strict=True):
        r.score = s
    assert [r.name for r in nodetest.sort_results(rs)] == ["B", "A", "C"]


@pytest.mark.parametrize(
    "ip, pings, tcp, expect",
    [
        ("51.178.130.10", [20.0], [0.4, 0.6], "只用了 0.4 ms"),  # TUN：握手在本机完成
        ("51.178.130.10", [], [0.9], "只用了 0.9 ms"),  # ICMP 也被吞了
        ("51.178.130.10", [80.0, 82.0], [12.0], "比 ping 80 ms 快得多"),
        ("198.18.0.7", [], [1.0], "fake-ip"),
        ("51.178.130.10", [20.0], [21.0, 23.0], ""),
        ("51.178.130.10", [3.0], [2.5], ""),  # 很近的真服务器
        ("192.168.1.10", [0.5], [0.4], ""),  # 局域网
    ],
)
def test_proxy_heuristic(ip, pings, tcp, expect):
    r = NodeResult("X", ip, 6450, ip=ip, pings=pings, ping_sent=max(len(pings), 1), tcp=tcp, tcp_sent=len(tcp))
    got = nodetest.proxy_suspicion(r)
    assert (expect in got) if expect else got == ""


def test_proxy_note_in_report():
    report = run({"51.178.130.10": [30.0]}, {"51.178.130.10": 0.5}, nodes=NODES[:1])
    notes = "\n".join(report.notes())
    assert "结果可能被代理/TUN 干扰" in notes and "F2" in notes
    assert report.summary()["proxy"] is True


def test_cancel_stops_early():
    cancel = threading.Event()
    seen = []

    def progress(index, result, stage):
        seen.append((index, stage))
        if index == 1:
            cancel.set()

    report = run({"51.178.130.10": [20.0]}, {"51.178.130.10": 21.0}, progress=progress, cancel=cancel)
    assert report.cancelled
    assert max(i for i, _ in seen) == 1
    assert report.results[0].name == "F2" and report.results[0].tcp_sent == 3
    assert "测速已取消" in report.notes()[0]


def test_resolve_failure_is_reported():
    def resolver(host):
        raise socket.gaierror(11001, "getaddrinfo failed")

    cfg = Config([Node("X", "nodes.example.invalid")])
    report = nodetest.run(cfg, pinger=FakePinger({}), connect=fake_connect({}), resolver=resolver, gap=0)
    assert report.results[0].error.startswith("解析失败") and report.best is None


# ---------------------------------------------------------------- nodes.json


def test_config_defaults_when_missing(tmp_path):
    cfg = nodetest.load_config(tmp_path / "nodes.json")
    assert [n.name for n in cfg.nodes] == ["F2", "E2", "R2", "T2"]
    assert cfg.nodes[0] == Node("F2", "51.178.130.10", 6450)
    assert (cfg.ping_count, cfg.tcp_count, cfg.timeout_ms, cfg.warning) == (10, 3, 1500, "")


def test_config_object_form(tmp_path):
    path = tmp_path / "nodes.json"
    path.write_text(json.dumps({
        "port": 6451, "ping_count": 5, "tcp_count": 2, "timeout_ms": 800,
        "nodes": [{"name": "F2", "host": "51.178.130.10"}, {"name": "X9", "host": "rithmic.example.com", "port": 443}],
    }), encoding="utf-8-sig")  # 记事本存的 UTF-8 带 BOM
    cfg = nodetest.load_config(path)
    assert cfg.nodes == [Node("F2", "51.178.130.10", 6451), Node("X9", "rithmic.example.com", 443)]
    assert (cfg.ping_count, cfg.tcp_count, cfg.timeout_ms) == (5, 2, 800)
    assert cfg.source == "nodes.json" and cfg.warning == ""


def test_config_list_form_and_bad_entries():
    cfg = nodetest.parse_config(json.dumps([
        {"name": "A", "host": "1.2.3.4"}, {"name": "", "host": "1.2.3.5"}, {"name": "B", "host": "bad host"}, "x",
    ]))
    assert cfg.nodes == [Node("A", "1.2.3.4")]
    assert "跳过无效节点" in cfg.warning and "B" in cfg.warning


@pytest.mark.parametrize("text, words", [
    ("{not json", "不是有效的 JSON"), ('{"servers": []}', "没有 nodes 数组"), ('{"nodes": []}', "没有有效节点"),
])
def test_config_errors_fall_back(text, words):
    cfg = nodetest.parse_config(text)
    assert [n.name for n in cfg.nodes] == ["F2", "E2", "R2", "T2"] and words in cfg.warning


def test_config_clamps_values():
    cfg = nodetest.parse_config(json.dumps({"ping_count": 999, "timeout_ms": 1, "tcp_count": True,
                                            "nodes": [{"name": "A", "host": "1.2.3.4", "port": 70000}]}))
    assert (cfg.ping_count, cfg.timeout_ms, cfg.tcp_count) == (50, 100, 3)
    assert cfg.nodes[0].port == 65535


# ---------------------------------------------------------------- 真实套接字 / 上次结果


def test_tcp_connect_ms_real_socket():
    server = socket.socket()
    server.bind(("127.0.0.1", 0))
    server.listen(4)
    port = server.getsockname()[1]
    try:
        ms, err = nodetest.tcp_connect_ms("127.0.0.1", port, 1500)
        assert err == "" and 0 <= ms < 1500
    finally:
        server.close()
    ms, err = nodetest.tcp_connect_ms("127.0.0.1", port, 500)
    assert ms is None and err


def test_tcp_connect_uses_monotonic_clock(monkeypatch):
    ticks = iter([10.0, 10.0125])

    class Sock:
        def settimeout(self, t):
            self.t = t

        def connect(self, addr):
            pass

        def close(self):
            pass

    monkeypatch.setattr(nodetest.socket, "socket", lambda *a: Sock())
    ms, err = nodetest.tcp_connect_ms("1.2.3.4", 6450, 1500, clock=lambda: next(ticks))
    assert err == "" and ms == pytest.approx(12.5)


def test_tcp_timeout_message(monkeypatch):
    class Sock:
        def settimeout(self, t):
            pass

        def connect(self, addr):
            raise socket.timeout("timed out")

        def close(self):
            pass

    monkeypatch.setattr(nodetest.socket, "socket", lambda *a: Sock())
    assert nodetest.tcp_connect_ms("1.2.3.4", 6450, 1500) == (None, "超时")


def test_make_pinger_off_windows():
    if nodetest.os.name != "nt":
        assert nodetest.make_pinger() is None


@pytest.mark.skipif(nodetest.os.name != "nt", reason="IcmpSendEcho 只在 Windows 上有")
def test_icmp_loopback_on_windows():
    pinger = nodetest.make_pinger()
    assert pinger is not None
    try:
        rtt = pinger.ping("127.0.0.1", 1000)
        assert rtt is not None and 0 <= rtt < 1000
        assert pinger.ping("192.0.2.1", 300) is None  # TEST-NET-1，不可达
    finally:
        pinger.close()


def test_last_result_roundtrip():
    assert nodetest.load_last() is None
    assert "还没测过" in nodetest.last_text(None)
    report = run({"51.178.130.10": [20.0]}, {"51.178.130.10": 21.0}, nodes=NODES[:1])
    nodetest.save_last(report)
    data = nodetest.load_last()
    assert data["best"] == "F2" and data["rows"][0]["score"] == 22.1
    text = nodetest.last_text(data)
    assert text.startswith("推荐 F2（51.178.130.10）") and "评分 22.1" in text
