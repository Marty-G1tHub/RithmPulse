"""1.0.5–1.0.11 Rithmic 网关测速：内置地址表、生成脚本、并发测速、中位数/抖动、快速模式、fake-ip 提示。"""
import os
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

import nodetest
import rithmic_nodes
import rithmictest
from rithmictest import Endpoint, Gateway

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))
import gen_rithmic_nodes  # noqa: E402


def test_generated_module_is_up_to_date():
    out = subprocess.run([sys.executable, str(ROOT / "tools" / "gen_rithmic_nodes.py"), "--check"],
                         capture_output=True, text=True, encoding="utf-8", errors="replace",
                         env={**os.environ, "PYTHONIOENCODING": "cp1252"})
    assert out.returncode == 0, out.stdout + out.stderr


def test_builtin_gateways_cover_all_files():
    gws = rithmictest.builtin_gateways()
    files = list((ROOT / "tools" / "rithmic_params").glob("*connection_params*.txt"))
    assert len(gws) == len(files) == 15
    assert rithmic_nodes.SYSTEM == "Rithmic Paper Trading"
    names = [g.name for g in gws]
    assert names == sorted(names, key=str.lower) and "Frankfurt" in names and "Chicago Area Summary" in names
    for g in gws:
        assert g.broker is not None, g.name
        assert g.endpoints[0] is g.broker
    targets = rithmictest.unique_targets(gws)
    assert len(targets) >= 70 and len(targets) == len(set(targets))
    fast_targets = rithmictest.unique_targets(gws, brokers_only=True)
    assert 10 <= len(fast_targets) <= 15
    for host, port in targets:
        assert gen_rithmic_nodes.valid_host(host) and 0 < port < 65536


def test_generated_module_has_no_user_data():
    text = (ROOT / "src" / "rithmic_nodes.py").read_text(encoding="utf-8")
    for bad in ("USER", "my_user_name", "PASSWORD", "password", "MML_SSL_CLNT_AUTH_FILE"):
        assert bad not in text


def test_generator_rejects_unknown_hosts():
    base = ("System Name  : Rithmic Paper Trading\nGateway Name : Test\nFile Version : 1\n"
            "   * USER=my_user_name (put your user name)\n")
    ok = gen_rithmic_nodes.parse(base + "   * MML_LOC_BROK_ADDR=ritpz1.rithmic.com:63100\n", "t")
    assert ok["endpoints"] == [("ritpz1.rithmic.com", 63100, ("broker",))]
    assert "my_user_name" not in repr(ok)
    for bad in ("evil.example.com:63100", "ritpz1.rithmic.com", "ritpz1.rithmic.com:0", "user:pass@x.rithmic.com:1"):
        with pytest.raises(ValueError):
            gen_rithmic_nodes.parse(base + f"   * MML_LOC_BROK_ADDR={bad}\n", "t")


def test_generator_keeps_first_section_and_merges_roles():
    text = ("Gateway Name : G\n"
            "   * MML_LOC_BROK_ADDR=a.rithmic.com:1~b.rithmic.com:2\n"
            "   * MML_DMN_SRVR_ADDR=b.rithmic.com:2~c.theomne.net:3\n"
            "   * MML_LOC_BROK_ADDR=zzz.rithmic.com:9\n")
    eps = gen_rithmic_nodes.parse(text, "t")["endpoints"]
    assert eps == [("a.rithmic.com", 1, ("broker",)), ("b.rithmic.com", 2, ("broker", "domain")),
                   ("c.theomne.net", 3, ("domain",))]


SHARED = Endpoint("d.rithmic.com", 65000, ("domain",))
GWS = [
    Gateway("Alpha", "dm", "md", (Endpoint("a.rithmic.com", 63100, ("broker",)), SHARED)),
    Gateway("Beta", "dm", "md", (Endpoint("b.rithmic.com", 63100, ("broker",)), SHARED,
                                 Endpoint("x.rithmic.com", 56000, ("license",)))),
    Gateway("Gamma", "dm", "md", (Endpoint("g.rithmic.com", 64100, ("broker",)), SHARED)),
]
DNS = {"a.rithmic.com": "203.0.113.1", "b.rithmic.com": "203.0.113.2", "d.rithmic.com": "203.0.113.4",
       "g.rithmic.com": "203.0.113.7"}
TCP = {"203.0.113.1": [40.0], "203.0.113.2": [25.0, 26.0, 27.0], "203.0.113.4": [100.0], "203.0.113.7": [None]}


class Fakes:
    def __init__(self, dns=DNS, tcp=TCP, delay=0.0):
        self.dns, self.tcp, self.delay = dict(dns), {k: list(v) for k, v in tcp.items()}, delay
        self.resolved, self.connects = [], []
        self.active = self.peak = 0
        self.lock = threading.Lock()

    def resolver(self, host):
        with self.lock:
            self.resolved.append(host)
        if host not in self.dns:
            raise OSError(11001, "主机不存在")
        return self.dns[host]

    def connect(self, ip, port, timeout_ms):
        with self.lock:
            self.active += 1
            self.peak = max(self.peak, self.active)
            self.connects.append((ip, port))
        try:
            if self.delay:
                time.sleep(self.delay)
            seq = self.tcp.get(ip, [None])
            with self.lock:
                value = seq.pop(0) if len(seq) > 1 else seq[0]
            return (value, "") if value is not None else (None, "超时")
        finally:
            with self.lock:
                self.active -= 1


def run(fakes=None, **kw):
    fakes = fakes or Fakes()
    return rithmictest.run(GWS, connect=fakes.connect, resolver=fakes.resolver, **kw), fakes


def test_each_host_resolved_once_and_each_target_tested_once():
    report, f = run(workers=3)
    assert sorted(f.resolved) == sorted({"a.rithmic.com", "b.rithmic.com", "d.rithmic.com", "g.rithmic.com",
                                         "x.rithmic.com"})
    assert f.connects.count(("203.0.113.4", 65000)) == 3
    assert report.targets == 5 and report.hosts == 5
    shared = [r for g in report.gateways for e, r in g.endpoints if e.host == "d.rithmic.com"]
    assert len(shared) == 3 and all(r is shared[0] for r in shared)


def test_brokers_only_fast_mode_skips_shared_endpoints():
    report, f = run(brokers_only=True)
    assert report.brokers_only is True
    assert report.targets == 3
    assert ("203.0.113.4", 65000) not in f.connects
    assert "x.rithmic.com" not in f.resolved
    assert report.best.name == "Beta" and "快速模式" in report.reason()


def test_gateway_score_is_broker_median_and_rejects_spike():
    fakes = Fakes(tcp={**TCP, "203.0.113.2": [420.0, 25.0, 26.0]})
    report, _ = run(fakes)
    beta = next(g for g in report.gateways if g.name == "Beta")
    assert beta.score == 26.0 and beta.broker.tcp_jitter == 395.0
    assert report.best is beta
    assert "波动 395 ms" in report.reason()


def test_colo75_summary_vs_nonsummary_feed_mode():
    gws = rithmictest.builtin_gateways()
    c75 = next(g for g in gws if g.name == "Colo 75")
    c75s = next(g for g in gws if g.name == "Colo 75 Summary")
    assert rithmictest.GatewayResult(c75, []).feed_mode == "非聚合逐笔"
    assert rithmictest.GatewayResult(c75s, []).feed_mode == "聚合行情"


def test_gateway_score_is_broker_tcp_and_best_is_recommended():
    report, _ = run()
    assert [g.name for g in report.gateways] == ["Beta", "Alpha", "Gamma"]
    beta, alpha, gamma = report.gateways
    assert beta.score == 26 and alpha.score == 40
    assert gamma.score == rithmictest.UNUSABLE and rithmictest.fmt_score(gamma) == "不推荐"
    assert report.best is beta
    assert (beta.reachable, beta.total, beta.fastest, beta.median) == (2, 3, 26, 63)
    assert (gamma.reachable, gamma.total) == (1, 2)
    reason = report.reason()
    assert reason.startswith("网关服务器 b.rithmic.com:63100 TCP 中位 26 ms") and "可达 2/3" in reason


def test_partial_tcp_failures_add_penalty():
    report, _ = run(Fakes(tcp={**TCP, "203.0.113.2": [10.0, None, None]}))
    beta = next(g for g in report.gateways if g.name == "Beta")
    assert beta.score == round(10 + 66.7 * 20, 1)
    assert report.best.name == "Alpha"


def test_dns_failure_is_marked_and_not_connected():
    report, f = run()
    x = next(r for g in report.gateways for e, r in g.endpoints if e.host == "x.rithmic.com")
    assert x.error.startswith("DNS 解析失败") and x.tcp_sent == 0
    assert all(port != 56000 for _, port in f.connects)
    assert report.dns_failed_hosts == ["x.rithmic.com"]
    assert any(n.startswith("DNS 解析失败：x.rithmic.com") for n in report.notes())


def test_no_gateway_usable():
    report, _ = run(Fakes(tcp={}))
    assert report.best is None
    assert "没有可用的 Rithmic 网关" in report.reason()
    assert report.summary()["best"] == ""


def test_fake_ip_answers_are_flagged():
    dns = {k: f"198.18.0.{i + 1}" for i, k in enumerate(DNS)}
    report, _ = run(Fakes(dns=dns, tcp={v: [0.4] for v in dns.values()}))
    assert len(report.fake_ip_hosts) == 4
    assert all(g.proxy for g in report.gateways)
    notes = "\n".join(report.notes())
    assert nodetest.PROXY_NOTE in notes and "198.18.0.0/15" in notes and "*.rithmic.com" in notes
    assert report.summary()["proxy"] is True and report.summary()["fake_ip"] == 4


def test_sub_2ms_tcp_to_public_ip_is_flagged():
    report, _ = run(Fakes(dns={**DNS, "a.rithmic.com": "8.8.8.8"}, tcp={**TCP, "8.8.8.8": [0.6]}))
    alpha = next(g for g in report.gateways if g.name == "Alpha")
    assert alpha.proxy and "2 ms" not in alpha.broker.proxy and "0.6 ms" in alpha.broker.proxy
    assert any("a.rithmic.com" in n for n in report.notes())


def test_concurrency_is_bounded_but_parallel():
    many = [Gateway(f"G{i:02d}", "", "", (Endpoint(f"h{i}.rithmic.com", 63100, ("broker",)),)) for i in range(40)]
    f = Fakes(dns={f"h{i}.rithmic.com": f"203.0.113.{i + 1}" for i in range(40)},
              tcp={f"203.0.113.{i + 1}": [float(i + 5)] for i in range(40)}, delay=0.01)
    seen = []
    start = time.perf_counter()
    report = rithmictest.run(many, progress=lambda d, t, s: seen.append((d, t)), connect=f.connect,
                             resolver=f.resolver, workers=6)
    elapsed = time.perf_counter() - start
    assert 2 <= f.peak <= 6
    assert len(f.connects) == 120
    assert elapsed < 120 * 0.01
    assert report.best.name == "G00"
    assert sorted(d for d, _ in seen) == list(range(1, 81)) and {t for _, t in seen} == {80}


def test_cancel_stops_quickly_and_marks_report():
    many = [Gateway(f"G{i:02d}", "", "", (Endpoint(f"h{i}.rithmic.com", 63100, ("broker",)),)) for i in range(60)]
    f = Fakes(dns={f"h{i}.rithmic.com": "203.0.113.9" for i in range(60)}, tcp={"203.0.113.9": [5.0]}, delay=0.02)
    cancel = threading.Event()
    calls = []

    def progress(done, total, text):
        calls.append(done)
        if done == 70:
            cancel.set()

    report = rithmictest.run(many, progress=progress, cancel=cancel, connect=f.connect, resolver=f.resolver,
                             workers=4)
    assert report.cancelled
    assert len(f.connects) < 60 * 3
    assert any(n.startswith("测速已取消") for n in report.notes())


def test_icmp_is_optional_and_uses_one_pinger_per_worker():
    made = []

    class Pinger:
        def __init__(self):
            self.thread = threading.get_ident()
            self.closed = False
            self.calls = []
            made.append(self)

        def ping(self, ip, timeout_ms):
            assert threading.get_ident() == self.thread
            self.calls.append(ip)
            return 12.0

        def close(self):
            self.closed = True

    report, _ = run(workers=2)
    assert report.icmp is False and all(r.avg_ping is None for g in report.gateways for _, r in g.endpoints)
    report, _ = run(workers=2, make_pinger=Pinger, ping_count=4)
    assert report.icmp is True
    assert 1 <= len(made) <= 2 and all(p.closed for p in made)
    pinged = [ip for p in made for ip in p.calls]
    assert sorted(set(pinged)) == sorted(set(DNS.values())) and len(pinged) == 4 * len(DNS)
    assert report.best.broker.avg_ping == 12.0
    assert report.best.score == 26


def test_icmp_skips_fake_ip():
    made = []

    class Pinger:
        def __init__(self):
            self.calls = []
            made.append(self)

        def ping(self, ip, timeout_ms):
            self.calls.append(ip)
            return 1.0

    dns = {k: "198.18.0.9" for k in DNS}
    run(Fakes(dns=dns), make_pinger=Pinger)
    assert all(not p.calls for p in made)


def test_last_result_keeps_both_parts():
    rep, _ = run()
    atas = nodetest.run(nodetest.Config([nodetest.Node("F2", "51.178.130.10")]), pinger=None,
                        connect=lambda ip, port, t: (20.0, ""), resolver=lambda h: h, gap=0)
    nodetest.save_last(rithmic=rep)
    data = nodetest.load_last()
    assert data["rithmic"]["best"] == "Beta" and "best" not in data
    text = nodetest.last_text(data)
    assert text.startswith("Rithmic 推荐网关 Beta（b.rithmic.com:63100）")
    nodetest.save_last(atas)
    data = nodetest.load_last()
    assert data["best"] == "F2" and data["rithmic"]["best"] == "Beta"
    lines = nodetest.last_text(data).splitlines()
    assert lines[0].startswith("推荐 F2（51.178.130.10）") and any(x.startswith("Rithmic 推荐网关 Beta") for x in lines)
    nodetest.save_last(atas, None)
    assert nodetest.load_last()["rithmic"]["best"] == "Beta"
