import os
import time
from datetime import datetime

import parse
from collector import Collector
from conftest import alert, login_block


class Clock:
    def __init__(self):
        self.t = 1000.0

    def __call__(self):
        return self.t


def make(tree, clock=None, now=None):
    return Collector(tree.rlog, tree.app, tree.live, clock=clock or Clock(), now=now or datetime.now)


def write_live(path, market, state="ok", seq=1, age=0, orders="", feed="", last="", peak=""):
    # 1.0.8：可选追加 feed/last/peak；缺省仍写 6 列，兼容旧解析
    base = f"2026-01-05 12:00:00.000\t{market}\t{orders}\t{state}\t{seq}\t{age}"
    if feed or last or peak:
        base += f"\t{feed}\t{last}\t{peak}"
    path.write_text(base + "\n", encoding="utf-8")


def test_empty_tree(tree):
    snap = make(tree).poll()
    assert snap["source"] == "" and snap["median"] is None
    assert parse.overall(snap["plants"]) == ("等待日志", "muted")


def test_latest_session_and_rotation(tree):  # G8
    old = tree.rlog / "rlogs_20260104090000.000"
    old.write_text(alert("MarketData", "LoginFailed", "old"))
    os.utime(old, (time.time() - 86400, time.time() - 86400))
    first = tree.rlog / "rlogs_20260105090000.000"
    first.write_text(login_block())
    col = make(tree)
    snap = col.poll()
    assert snap["source"] == first.name
    assert parse.overall(snap["plants"]) == ("已连接", "ok")
    assert snap["latency_started"].startswith("2026-01-05")
    second = tree.rlog / "rlogs_20260105090000.001"
    second.write_text(alert("MarketData", "ConnectionBroken", "reset", "2026-01-05 11:00:00"))
    os.utime(tree.rlog, None)
    st = tree.rlog.stat()
    os.utime(tree.rlog, ns=(st.st_atime_ns, st.st_mtime_ns + 1_000_000))
    snap = col.poll()
    assert snap["source"] == second.name
    assert snap["plants"]["Market Data"]["code"] == "ConnectionBroken"
    assert snap["plants"]["PnL"]["code"] == "LoginComplete"  # 前一份文件里的状态还在


def test_snapshot_is_independent_copy(tree):  # G4
    (tree.rlog / "rlogs_20260105090000.000").write_text(login_block())
    col = make(tree)
    a = col.poll()
    a["plants"]["PnL"]["code"] = "tampered"
    b = col.poll()
    assert b["plants"]["PnL"]["code"] == "LoginComplete"
    assert a is not b


def test_app_log_across_midnight_and_age(tree):  # G12
    (tree.rlog / "rlogs_20260105230000.000").write_text(login_block())
    (tree.app / "app_20260105.log").write_text(
        "2026-01-05 23:00:05 INFO Server: Rithmic Paper Trading. Chicago Area\n"
        "2026-01-05 23:30:00 WARN market data latency: median 300 ms, peak 800 ms\n"
    )
    (tree.app / "app_20260106.log").write_text("2026-01-06 00:10:00 INFO nothing\n")
    (tree.app / "app_20260101.log").write_text("2026-01-01 10:00:00 Server: Rithmic 01. Europe\n")
    now = datetime(2026, 1, 6, 0, 0, 0)
    snap = make(tree, now=lambda: now).poll()
    assert snap["region"] == "Chicago Area"
    assert snap["median"] == 300 and snap["latency_source"] == "log"
    assert snap["latency_age"] == 1800 and snap["latency_stale"] is True


def test_live_used_only_while_sequence_moves(tree):  # P4 / G1
    (tree.rlog / "rlogs_20260105090000.000").write_text(login_block())
    clock = Clock()
    col = make(tree, clock)
    write_live(tree.live, 120, seq=1)
    snap = col.poll()
    assert snap["latency_source"] == "live" and snap["median"] == 120
    clock.t += 20  # 序号 20 秒没动：探针死了
    assert col.poll()["latency_source"] != "live"
    write_live(tree.live, 130, seq=2)
    assert col.poll()["median"] == 130


def test_stale_or_zero_value_not_used(tree):  # S2
    (tree.rlog / "rlogs_20260105090000.000").write_text(login_block())
    clock = Clock()
    col = make(tree, clock)
    write_live(tree.live, 120, state="stale", seq=1, age=90_000)
    snap = col.poll()
    assert snap["latency_source"] != "live" and snap["probe_state"] == "stale"
    write_live(tree.live, 0, state="zero", seq=2)
    assert col.poll()["latency_source"] != "live"


def test_live_ignored_when_market_data_closed(tree):  # S2
    text = login_block() + alert("MarketData", "ConnectionClosed", stamp="2026-01-05 10:00:00")
    (tree.rlog / "rlogs_20260105090000.000").write_text(text)
    col = make(tree)
    write_live(tree.live, 120, seq=1)
    snap = col.poll()
    assert snap["latency_source"] != "live"
    assert "行情连接已断开" in snap["probe_note"]


def test_old_live_file_not_trusted_on_first_sight(tree):
    write_live(tree.live, 120, seq=5)
    old = time.time() - 600
    os.utime(tree.live, (old, old))
    assert make(tree).poll()["latency_source"] != "live"


def test_rolling_stats(tree):  # P6
    (tree.rlog / "rlogs_20260105090000.000").write_text(login_block())
    clock = Clock()
    col = make(tree, clock)
    for seq, value in enumerate([10, 20, 30, 40, 50, 60, 70, 80, 90, 100], start=1):
        write_live(tree.live, value, seq=seq)
        clock.t += 1
        snap = col.poll()
    assert snap["stats"]["max"] == 100 and snap["stats"]["n"] == 10
    assert snap["stats"]["p50"] in (50, 60) and snap["stats"]["p95"] >= 90
    clock.t += 400
    write_live(tree.live, 5, seq=99)
    assert col.poll()["stats"] is None  # 旧样本滑出 5 分钟窗口


def test_dxfeed_feed_from_app_log_and_market_down_gate(tree):
    """1.0.7：延迟行带 dxFeed 连接器名时，旧的 Rithmic Market Data 断开不拦实时读数。"""
    text = login_block() + alert("MarketData", "ConnectionClosed", stamp="2026-01-05 10:00:00")
    (tree.rlog / "rlogs_20260105090000.000").write_text(text)
    (tree.app / "app_20260105.log").write_text(
        "2026-01-05 10:05:00 WARN Latency manager: dxFeed prop Data market data latency: median 1394 ms, peak 1394 ms\n"
    )
    col = make(tree)
    snap = col.poll()
    assert snap["latency_feed"] == "dxFeed prop Data" and snap["latency_feed_kind"] == "dxFeed"
    assert snap["latency_source"] == "log" and snap["median"] == 1394
    write_live(tree.live, 120, seq=1)
    snap = col.poll()
    assert snap["latency_source"] == "live" and snap["median"] == 120
    assert not snap["live_market_down"] and "行情连接已断开" not in snap["probe_note"]


def test_live_feed_overrides_app_log_and_carries_last_peak(tree):
    """1.0.8：live 行带 feed/last/peak 时优先用探针名，并填入快照。"""
    (tree.rlog / "rlogs_20260105090000.000").write_text(login_block())
    (tree.app / "app_20260105.log").write_text(
        "2026-01-05 10:05:00 WARN Latency manager: Rithmic Paper Trading market data latency: median 200 ms, peak 400 ms\n"
    )
    col = make(tree)
    write_live(tree.live, 120, seq=1, feed="dxFeed prop Data", last="95", peak="210")
    snap = col.poll()
    assert snap["latency_source"] == "live" and snap["median"] == 120
    assert snap["latency_feed"] == "dxFeed prop Data" and snap["latency_feed_kind"] == "dxFeed"
    assert snap["last"] == 95 and snap["peak"] == 210


def write_live_rows(path, rows, seq=1):
    """1.0.9：多行实时文件，rows 里最后一个是主读数。每项 (market, feed)。"""
    text = "".join(
        f"2026-01-05 12:00:00.000\t{market}\t\tok\t{seq}\t0\t{feed}\t\t\n" for market, feed in rows
    )
    path.write_text(text, encoding="utf-8")


def test_dual_sources_both_shown(tree):
    """1.0.9：dxFeed 与 Rithmic 同时连着时两个读数都进快照，主读数排第一。"""
    (tree.rlog / "rlogs_20260105090000.000").write_text(login_block())
    (tree.app / "app_20260105.log").write_text(
        "2026-01-05 10:05:00 WARN Latency manager: Rithmic Paper Trading market data latency: median 700 ms, peak 900 ms\n"
    )
    col = make(tree)
    write_live_rows(tree.live, [(571, "Rithmic[Apex]"), (108, "TheTradingPit dxFeed")])
    snap = col.poll()
    assert snap["latency_source"] == "live" and snap["median"] == 108
    assert snap["latency_feed"] == "TheTradingPit dxFeed" and snap["latency_feed_kind"] == "dxFeed"
    assert snap["latency_feed_from"] == "live"
    assert [(s["kind"], s["market"]) for s in snap["sources"]] == [("dxFeed", 108), ("Rithmic", 571)]


def test_unnamed_source_is_unknown_not_log_name(tree):
    """两个源时没名字的那个不借日志名（避免把旧 Rithmic 名贴到别的源上），AX 当作没名字。"""
    (tree.rlog / "rlogs_20260105090000.000").write_text(login_block())
    (tree.app / "app_20260105.log").write_text(
        "2026-01-05 10:05:00 WARN Latency manager: Rithmic Paper Trading market data latency: median 700 ms, peak 900 ms\n"
    )
    col = make(tree)
    write_live_rows(tree.live, [(571, "AX"), (108, "dxFeed prop Data")])
    snap = col.poll()
    assert [(s["feed"], s["kind"]) for s in snap["sources"]] == [("dxFeed prop Data", "dxFeed"), ("", "")]
    assert snap["latency_feed"] == "dxFeed prop Data"


def test_rithmic_down_keeps_dxfeed_source(tree):
    """Rithmic 行情断开：Rithmic 源不采用，dxFeed 源照常。"""
    text = login_block() + alert("MarketData", "ConnectionClosed", stamp="2026-01-05 10:00:00")
    (tree.rlog / "rlogs_20260105090000.000").write_text(text)
    col = make(tree)
    write_live_rows(tree.live, [(108, "dxFeed prop Data"), (571, "Rithmic[Apex]")])
    snap = col.poll()
    assert snap["latency_source"] == "live" and snap["median"] == 108
    assert [s["kind"] for s in snap["sources"]] == ["dxFeed"]
    assert not snap["live_market_down"]
    write_live_rows(tree.live, [(571, "Rithmic[Apex]")], seq=2)
    snap = col.poll()
    assert snap["latency_source"] != "live" and snap["live_market_down"]


def test_live_recovery_does_not_keep_old_value(tree):
    """1.0.10：ok → not_found/scanning → ok(新值)：旧延迟不得继续显示。"""
    (tree.rlog / "rlogs_20260105090000.000").write_text(login_block())
    (tree.app / "app_20260105.log").write_text("")
    col = make(tree)
    write_live(tree.live, 120, seq=1)
    snap = col.poll()
    assert snap["median"] == 120 and snap["latency_source"] == "live"
    write_live(tree.live, "", state="not_found", seq=2)
    snap = col.poll()
    assert snap["latency_source"] != "live" and snap["probe_state"] == "not_found"
    write_live(tree.live, 85, seq=3)
    snap = col.poll()
    assert snap["latency_source"] == "live" and snap["median"] == 85


def test_scanning_heartbeat_drops_stale_live_value(tree):
    """1.0.10：探针进入 scanning 时不得继续采用上一秒的 ok 读数。"""
    (tree.rlog / "rlogs_20260105090000.000").write_text(login_block())
    (tree.app / "app_20260105.log").write_text(
        "2026-01-05 10:05:00 WARN Latency manager: Rithmic Paper Trading market data latency: median 200 ms, peak 400 ms\n"
    )
    col = make(tree)
    write_live(tree.live, 120, seq=1)
    assert col.poll()["latency_source"] == "live"
    write_live(tree.live, "", state="scanning", seq=2)
    snap = col.poll()
    assert snap["latency_source"] != "live" and snap["probe_state"] == "scanning"
    assert snap["median"] != 120


def test_dual_source_after_rithmic_gone_does_not_keep_old_rithmic(tree):
    """1.0.10：双源文件变成只剩 dxFeed 时，快照里不得残留旧 Rithmic 读数。"""
    (tree.rlog / "rlogs_20260105090000.000").write_text(login_block())
    (tree.app / "app_20260105.log").write_text("")
    col = make(tree)
    write_live_rows(tree.live, [(571, "Rithmic[Apex]"), (108, "TheTradingPit dxFeed")], seq=1)
    snap = col.poll()
    assert [s["kind"] for s in snap["sources"]] == ["dxFeed", "Rithmic"]
    write_live_rows(tree.live, [(95, "TheTradingPit dxFeed")], seq=2)
    snap = col.poll()
    assert snap["latency_source"] == "live" and snap["median"] == 95
    assert [s["kind"] for s in snap["sources"]] == ["dxFeed"]
    assert all(s["kind"] != "Rithmic" for s in snap["sources"])


def test_rolling_stats_bucketed_per_source_and_ignores_dropped_rithmic(tree):
    """1.0.11：近 5 分钟统计按源分桶；被 rithmic_down 丢弃的 Rithmic 样本不得污染 dxFeed 统计。"""
    text = login_block() + alert("MarketData", "ConnectionClosed", stamp="2026-01-05 10:00:00")
    (tree.rlog / "rlogs_20260105090000.000").write_text(text)
    clock = Clock()
    col = make(tree, clock)
    for seq, val in enumerate([100, 102, 104, 106, 108, 110], start=1):
        write_live_rows(tree.live, [(val, "dxFeed prop Data"), (999, "Rithmic[Apex]")], seq=seq)
        clock.t += 1
        snap = col.poll()
    assert snap["stats"] is not None
    assert snap["stats"]["max"] == 110 and snap["stats"]["p50"] in (104, 106)
    assert snap["dxfeed_only"] is True


def test_dxfeed_only_session_does_not_inherit_old_rithmic_start(tree):
    """1.0.11：纯 dxFeed 会话独立计时，不沿用几天前的旧 Rithmic rlog 会话起点。"""
    old = tree.rlog / "rlogs_20260101090000.000"
    old.write_text(login_block() + alert("MarketData", "ConnectionClosed", stamp="2026-01-01 10:00:00"))
    now = datetime(2026, 1, 5, 14, 30, 0)
    col = make(tree, now=lambda: now)
    write_live_rows(tree.live, [(95, "dxFeed prop Data")], seq=1)
    snap = col.poll()
    assert snap["dxfeed_only"] is True
    assert snap["latency_started"] == "2026-01-05 14:30:00"
