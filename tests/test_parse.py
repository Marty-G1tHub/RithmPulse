import json
from datetime import datetime, timedelta
from pathlib import Path

import parse
from conftest import PEER, alert, login_block

ROOT = Path(__file__).resolve().parent.parent


def test_peer_with_and_without_resolved_address():  # G7
    for line in (
        f"x login_agent_tp_md : Peer Address : {PEER}({PEER}):443",
        f"x login_agent_tp_md : Peer Address : {PEER}:443",
    ):
        state = parse.RlogState()
        state.feed(line)
        assert state.plants["Market Data"]["peer"] == PEER
        assert state.plants["Market Data"]["port"] == "443"


def test_server_name_live_and_paper():  # G6
    for line, region in (
        ("2026-01-05 09:00:01 Server: Rithmic Paper Trading. Chicago Area", "Chicago Area"),
        ("2026-01-05 09:00:01 Server: Rithmic paper trading. Chicago Area", "Chicago Area"),
        ("2026-01-05 09:00:01 Server: Rithmic 01. Europe", "Europe"),
    ):
        assert parse.parse_app(line)["region"] == region


def test_login_block_and_repository_close_is_normal():
    got = parse.parse_rlog(login_block())
    assert all(got["plants"][n]["code"] == "LoginComplete" for n in parse.PLANTS)
    assert parse.overall(got["plants"]) == ("已连接", "ok")
    assert parse.first_host(got["addrs"]["DmnSrvrAddr"]) == "md01.example.invalid:65000"


def test_bad_reason_survives_close():
    text = login_block() + alert("MarketData", "ConnectionBroken", "socket reset") + alert("MarketData", "ConnectionClosed")
    plants = parse.parse_rlog(text)["plants"]
    assert plants["Market Data"]["reason"] == "socket reset"
    assert parse.overall(plants) == ("连接中断", "bad")


def test_overall_all_closed_is_disconnected():  # G5
    plants = parse.blank_plants()
    for name in parse.PLANTS:
        plants[name]["code"] = "ConnectionClosed"
    assert parse.overall(plants) == ("已断开", "muted")
    plants["Market Data"]["code"] = "LoginComplete"
    assert parse.overall(plants) == ("部分断开", "bad")
    assert parse.overall(parse.blank_plants()) == ("等待日志", "muted")


def test_market_down_gate():  # S2
    plants = parse.blank_plants()
    assert not parse.market_down(plants)
    plants["Market Data"]["code"] = "ConnectionClosed"
    assert parse.market_down(plants)


def test_app_latency_respects_session_and_back_to_normal():
    text = (
        "2026-01-05 08:00:00 WARN market data latency: median 900 ms, peak 2000 ms\n"
        "2026-01-05 09:10:00 WARN market data latency: median 300 ms, peak 800 ms\n"
        "2026-01-05 09:12:00 INFO market data latency back to normal: median 40 ms, peak was 800 ms\n"
    )
    got = parse.parse_app(text, datetime(2026, 1, 5, 9, 0, 0))
    assert got["median"] == 40 and got["peak"] == 800 and got["normal"] is True
    assert got["latency_stamp"] == datetime(2026, 1, 5, 9, 12, 0)


def test_live_line_must_be_complete():  # G1
    ok = "2026-01-05 12:00:00.123\t146\t12\tok\t7\t500\n"
    assert parse.parse_live_text(ok)["market"] == 146
    for bad in (ok[:-1], "2026-01-05 12:00:00.123\t1", "", "2026-01-05 12:00:00.123\t146\t\n",
                "2026-01-05 12:00:00.123\tinf\t\tok\t1\t0\n", "x\t1\t2\tweird\t1\t0\n"):
        assert parse.parse_live_text(bad) is None


def test_live_state_only_line():
    got = parse.parse_live_text("2026-01-05 12:00:00.123\t\t\tscanning\t3\t\n")
    assert got["state"] == "scanning" and got["market"] is None


def test_session_start_plain_and_offset():  # G14
    name = "rlogs_20260105090000.000"
    assert parse.session_start(name) == datetime(2026, 1, 5, 9, 0, 0)
    created = datetime(2026, 1, 5, 17, 0, 3).timestamp()
    assert parse.session_start(name, created) == datetime(2026, 1, 5, 17, 0, 0)
    near = datetime(2026, 1, 5, 9, 0, 40).timestamp()
    assert parse.session_start(name, near) == datetime(2026, 1, 5, 9, 0, 0)
    far = datetime(2026, 10, 31, 14, 0, 0).timestamp()
    assert parse.session_start(name, far) == datetime(2026, 1, 5, 9, 0, 0)
    assert parse.session_start("other.000") is None


def test_rlog_session_key():
    assert parse.rlog_session_key("rlogs_20260105090000.002") == ("rlogs_20260105090000", 2)
    assert parse.rlog_session_key("rlogs_20260105090000.txt") is None


def test_format_helpers():
    start = datetime(2026, 1, 5, 9, 0, 0)
    assert parse.format_login(start, start + timedelta(hours=26, seconds=5)) == "26:00:05"
    assert parse.format_login(None) == "—"
    assert parse.format_age(30) == "30 秒前"
    assert parse.format_age(600) == "10 分钟前"
    assert parse.percentile([5, 1, 3, 2, 4], 0.5) == 3
    assert parse.percentile([], 0.5) is None


def test_app_latency_keeps_connector_name():  # 1.0.7
    text = (
        "2026-11-05 09:00:00 WARN Latency manager: Rithmic market data latency: median 1200 ms, peak 1500 ms\n"
        "2026-11-05 09:10:00 WARN Latency manager: dxFeed prop Data market data latency: median 1394 ms, peak 1394 ms\n"
        "2026-11-05 09:11:00 INFO Latency manager: dxFeed prop Data market data latency back to normal: "
        "median 684 ms, peak was 2129 ms\n"
    )
    got = parse.parse_app(text)
    assert got["median"] == 684 and got["peak"] == 2129 and got["normal"] is True
    assert got["feed"] == "dxFeed prop Data" and parse.feed_kind(got["feed"]) == "dxFeed"
    assert parse.feed_kind("Rithmic") == "Rithmic" and parse.feed_kind("") == ""
    assert parse.parse_app("2026-01-05 09:12:00 WARN market data latency: median 40 ms, peak 80 ms\n")["feed"] == ""


def test_live_line_with_feed_last_peak():
    old = "2026-01-05 12:00:00.123\t146\t12\tok\t7\t500\n"
    got = parse.parse_live_text(old)
    assert got["market"] == 146 and got["feed"] == "" and got["last"] is None and got["peak"] is None
    full = "2026-01-05 12:00:00.123\t146\t12\tok\t7\t500\tdxFeed prop Data\t95\t210\n"
    got = parse.parse_live_text(full)
    assert got["feed"] == "dxFeed prop Data" and got["last"] == 95 and got["peak"] == 210
    partial = "2026-01-05 12:00:00.123\t146\t\tok\t7\t500\tRithmic Paper\t\t\n"
    got = parse.parse_live_text(partial)
    assert got["feed"] == "Rithmic Paper" and got["last"] is None and got["peak"] is None
    assert parse.parse_live_text("a\tb\tc\n") is None


def test_looks_like_feed_whitelist_and_cs_parity():
    cases = json.loads((ROOT / "tests" / "feed_name_cases.json").read_text(encoding="utf-8"))
    assert tuple(cases["keywords"]) == parse.FEED_KEYWORDS
    cs = (ROOT / "probe" / "LiveProbe" / "FeedName.cs").read_text(encoding="utf-8")
    for kw in cases["keywords"]:
        assert f'"{kw}"' in cs
    for good in cases["accept"]:
        assert parse.looks_like_feed(good), good
    for bad in cases["reject"]:
        assert not parse.looks_like_feed(bad), bad
    assert not parse.looks_like_feed("x" * 121 + "dxfeed")
    for name, expected_kind in cases["kinds"].items():
        assert parse.feed_kind(name) == expected_kind, name


def test_live_feed_AX_is_dropped():
    got = parse.parse_live_text("2026-11-05 11:16:47.072\t109\t\tok\t47\t3000\tAX\t1\t\n")
    assert got["market"] == 109 and got["feed"] == ""


def test_live_multi_line():
    text = (
        "2026-11-05 11:16:47.072\t571\t\tok\t48\t0\tRithmic[Apex]\t\t\n"
        "2026-11-05 11:16:47.072\t108\t\tok\t48\t0\tdxFeed prop Data\t\t\n"
    )
    got = parse.parse_live_text(text)
    assert got["market"] == 108 and got["feed"] == "dxFeed prop Data" and got["seq"] == 48
    assert [s["feed"] for s in got["sources"]] == ["Rithmic[Apex]", "dxFeed prop Data"]
    assert [s["market"] for s in got["sources"]] == [571, 108]
    mixed = "2026-11-05 11:16:46.000\t500\t\tok\t47\t0\tRithmic[Apex]\t\t\n" + text.splitlines(True)[1]
    got = parse.parse_live_text(mixed)
    assert len(got["sources"]) == 1 and got["market"] == 108
    assert parse.parse_live_text(text.splitlines(True)[0] + "garbage\n") is None


def test_live_old_single_line_still_parses():
    for line in ("2026-01-05 12:00:00.123\t146\t12\tok\t7\t500\n",
                 "2026-01-05 12:00:00.123\t146\t12\tok\t7\t500\tdxFeed prop Data\t95\t210\n"):
        got = parse.parse_live_text(line)
        assert got["market"] == 146 and len(got["sources"]) == 1
