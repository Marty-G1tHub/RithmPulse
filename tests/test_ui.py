"""1.0.1–1.0.11 界面测试：滚轮、刷新、节点测速、dxFeed-only、快速模式与按网关展开。"""
import gc
import threading

import pytest

import uistate


def test_wheel_mouse_notch():
    assert uistate.wheel_steps(0, -120) == (3, 0)
    assert uistate.wheel_steps(0, 240) == (-6, 0)


def test_wheel_touchpad_accumulates():
    pending, total = 0, 0
    for _ in range(15):
        lines, pending = uistate.wheel_steps(pending, -8)
        total += lines
    assert total == 3 and pending == 0


def test_wheel_direction_change_keeps_remainder_sane():
    lines, pending = uistate.wheel_steps(0, -100)
    assert lines == 0 and pending == -100
    lines, pending = uistate.wheel_steps(pending, 100)
    assert lines == 0 and pending == 0


def test_scale_and_row_height():
    assert uistate.scale(64, 1.0) == 64
    assert uistate.scale(64, 1.5) == 96
    assert uistate.scale(64, 0.8) == 64
    assert uistate.row_height(400, 64, 44, 4) == 64
    assert uistate.row_height(200, 64, 44, 4) == 50
    assert uistate.row_height(100, 64, 44, 4) == 44


def test_restore_geometry():
    mons = [(0, 0, 1920, 1080)]
    assert uistate.restore_geometry("1000x700+100+50", (760, 520), (1920, 1080), mons) == "1000x700+100+50"
    assert uistate.restore_geometry("1000x700+2500+50", (760, 520), (1920, 1080), mons) == "1000x700"
    two = [*mons, (-1920, 0, 0, 1080)]
    assert uistate.restore_geometry("1000x700+-1500+50", (760, 520), (1920, 1080), two) == "1000x700+-1500+50"
    assert uistate.restore_geometry("100x100+10+10", (760, 520), (1920, 1080), mons) == "760x520+10+10"
    assert uistate.restore_geometry("5000x3000+0+0", (760, 520), (1920, 1080), mons) == "1920x1080+0+0"
    assert uistate.restore_geometry("garbage", (760, 520), (1920, 1080), mons) is None
    assert uistate.restore_geometry("", (760, 520), (1920, 1080), mons) is None


def test_state_roundtrip(tmp_path):
    uistate.save_state({"geometry": "900x600+1+2", "zoomed": False, "selected": 2})
    assert uistate.load_state() == {"geometry": "900x600+1+2", "zoomed": False, "selected": 2}
    uistate.state_path().write_text("{broken", encoding="utf-8")
    assert uistate.load_state() == {}


def test_page_changes():
    import watch

    old = [("a", "1"), ("b", "2"), ("c", "3")]
    assert watch.page_changes(None, old) is None
    assert watch.page_changes(old, list(old)) == []
    assert watch.page_changes(old, [("a", "1"), ("b", "9"), ("c", "3")]) == [1]
    assert watch.page_changes(old, [("a", "1"), ("x", "2"), ("c", "3")]) is None
    assert watch.page_changes(old, old[:2]) is None


tk = pytest.importorskip("tkinter")


@pytest.fixture
def app():
    import watch

    try:
        root = tk.Tk()
    except tk.TclError:
        pytest.skip("no display")
    application = watch.WatchApp(root)
    root.minsize(1, 1)
    root.geometry("900x600+0+0")
    root.update()
    yield application
    application.cancel()
    win = application.nodewin
    if win is not None and win.thread is not None:
        win.thread.join(timeout=5)
    root.destroy()
    del application, root, win
    gc.collect()


def _long_snapshot(median=100):
    import watch

    snap = watch.blank_snapshot()
    snap.update(
        median=median,
        latency_source="live",
        stats={"p50": 1, "p95": 2, "max": 3, "n": 9},
        subscribed=[f"SYM{i}" for i in range(40)],
        addrs={k: f"host-{k}.example.invalid:65000" for k in __import__("parse").ADDR_LABEL},
    )
    return snap


def _point_at(app, widget):
    root = app.root
    x = widget.winfo_rootx() + widget.winfo_width() // 2 - root.winfo_rootx()
    y = widget.winfo_rooty() + widget.winfo_height() // 2 - root.winfo_rooty()
    root.event_generate("<Motion>", warp=True, x=x, y=y)
    root.update()
    under = root.winfo_containing(*root.winfo_pointerxy())
    if under is not widget:
        pytest.skip("pointer warp not available")


class _Wheel:
    def __init__(self, delta):
        self.delta = delta


def test_list_never_scrolls(app):
    app.root.geometry("900x420")
    app.root.update()
    app._paint_list()
    _point_at(app, app.list)
    for _ in range(5):
        assert app._wheel(_Wheel(-120)) == "break"
        app.list.yview_scroll(1, "units")
    app.root.update()
    assert app.list.canvasy(0) <= 0
    assert app.list.yview()[0] == 0.0


def test_page_scroll_kept_on_refresh(app):
    app.root.geometry("900x420")
    app.snap = _long_snapshot(100)
    app._paint()
    app.root.update()
    app.page_body.yview_moveto(1.0)
    app.root.update()
    before = app.page_body.yview()[0]
    assert before > 0
    for median in range(101, 110):
        app.snap = _long_snapshot(median)
        app._paint()
        app.root.update()
        assert abs(app.page_body.yview()[0] - before) < 0.02
    assert "109 ms" in app.page_body.get("1.0", "end")


def test_text_selection_survives_refresh(app):
    app.snap = _long_snapshot(100)
    app._paint()
    app.page_body.tag_add("sel", "end-3l", "end-1c")
    app.snap = _long_snapshot(200)
    app._paint()
    assert app.page_body.tag_ranges("sel")


def test_wheel_over_page_scrolls(app):
    app.root.geometry("900x420")
    app.snap = _long_snapshot()
    app._paint()
    app.root.update()
    _point_at(app, app.page_body)
    app._wheel(_Wheel(-120))
    app.root.update()
    assert app.page_body.yview()[0] > 0


def test_keyboard_selection(app):
    app._move_selection(1)
    assert app.selected == 1
    app._move_selection(-2)
    assert app.selected == len(__import__("parse").PLANTS) - 1
    app._select(0)
    assert app.page_title.cget("text") == __import__("parse").PLANTS[0]


def test_window_state_and_restore(tmp_path):
    import watch

    try:
        root = tk.Tk()
    except tk.TclError:
        pytest.skip("no display")
    try:
        app = watch.WatchApp(root, {"selected": 3, "geometry": "800x560+10+20"})
        root.update()
        assert app.selected == 3
        state = app.window_state()
        assert state["selected"] == 3 and state["geometry"].startswith("800x560")
        app.cancel()
    finally:
        root.destroy()
    try:
        root = tk.Tk()
    except tk.TclError:
        pytest.skip("no display")
    try:
        app = watch.WatchApp(root, {"selected": 99, "geometry": 5})
        assert app.selected == 0
        app.cancel()
    finally:
        root.destroy()


def test_real_wheel_events(app):
    app.root.geometry("900x420")
    app.snap = _long_snapshot()
    app._paint()
    app.root.update()
    _point_at(app, app.page_body)
    app.page_body.event_generate("<MouseWheel>", delta=-120, x=20, y=20)
    app.root.update()
    assert app.page_body.index("@0,0") == "4.0"
    _point_at(app, app.list)
    for _ in range(3):
        app.list.event_generate("<MouseWheel>", delta=-120, x=20, y=20)
    app.root.update()
    assert app.list.canvasy(0) <= 0
    assert app.page_body.index("@0,0") == "4.0"


def test_footer_states_reason_first(app):
    import reasons

    snap = _long_snapshot()
    snap.update(latency_source="log", median=120, probe_state="access_denied")
    reasons.annotate(snap, {"kind": "starting", "since": 0.0}, 1000.0)
    app.snap = snap
    app._paint()
    app.root.update()
    foot = app.foot.cget("text")
    assert foot.startswith("读不到实时延迟：权限不足")
    assert "log" in foot
    body = app.page_body.get("1.0", "end")
    assert "实时读不到的原因" in body and "以管理员身份运行" in body
    snap = dict(snap, latency_source="live", probe_state="ok")
    reasons.annotate(snap, None, 1000.0)
    app.snap = snap
    app._paint()
    assert not app.foot.cget("text").startswith("读不到")


def _wait(app, cond, limit=5.0):
    import time as _t

    end = _t.monotonic() + limit
    while not cond() and _t.monotonic() < end:
        app.root.update()
        _t.sleep(0.02)
    app.root.update()
    return cond()


def _fake_gateways():
    import rithmictest
    from rithmictest import Endpoint, Gateway

    shared = Endpoint("ritpz01004.01.rithmic.com", 65000, ("domain",))
    return [
        Gateway("Alpha", "d", "md", (Endpoint("ritpz90001.rithmic.com", 63100, ("broker",)), shared)),
        Gateway("Beta", "d", "md", (Endpoint("ritpz90002.rithmic.com", 63100, ("broker",)), shared,
                                    Endpoint("ritpz90009.rithmic.com", 56000, ("license",)))),
    ], rithmictest


DX_DNS = {"get-prod-dxlink-rt.dxfeed.com": "198.51.100.1", "get-prod-ipf.dxfeed.com": "198.51.100.2",
          "authdxfeed.volumetricatrading.com": "198.51.100.3", "trading-dxfeed.thetradingpit.com": "198.51.100.4"}
DX_TLS = {"198.51.100.1": (200.0, 500.0, ""), "198.51.100.2": (150.0, 400.0, ""),
          "198.51.100.3": (None, None, "超时"), "198.51.100.4": (180.0, None, "TLS 被对端重置")}


def _fake_tls(ip, port, server_name):
    return DX_TLS.get(ip, (None, None, "超时"))


def _node_tools(slow=None, saved=None, mode="atas", gateways=None, dns=None, rithmic_full=False):
    import nodetest

    table = {"51.178.130.10": (20.0, 21.0), "142.132.201.231": (30.0, 31.0), "65.21.32.251": (10.0, 0.5),
             "135.181.115.236": (None, None), "203.0.113.1": (None, 40.0), "203.0.113.2": (None, 25.0),
             "203.0.113.3": (None, 100.0)}
    dns = dns if dns is not None else {"ritpz90001.rithmic.com": "203.0.113.1", "ritpz90002.rithmic.com": "203.0.113.2",
                                       "ritpz01004.01.rithmic.com": "203.0.113.3", **DX_DNS}

    class Pinger:
        def ping(self, ip, timeout_ms):
            if slow is not None:
                slow.wait(0.05)
            return table.get(ip, (None, None))[0]

        def close(self):
            pass

    def connect(ip, port, timeout_ms):
        value = table.get(ip, (None, None))[1]
        return (value, "") if value is not None else (None, "超时")

    def resolver(host):
        if host[0].isdigit():
            return host
        if host not in dns:
            raise OSError(11001, "主机不存在")
        return dns[host]

    return {
        "load_config": lambda: nodetest.Config(list(nodetest.DEFAULT_NODES)),
        "make_pinger": Pinger,
        "connect": connect,
        "resolver": resolver,
        "gap": 0,
        "save": ((lambda *parts: saved.append(parts)) if saved is not None else nodetest.save_last),
        "tls": _fake_tls,
        "mode": mode,
        "gateways": gateways if gateways is not None else _fake_gateways()[0],
        "workers": 4,
        "rithmic_full": rithmic_full,
    }


def _done(win):
    return win.thread is not None and not win.thread.is_alive() and win.status.cget("text").startswith(("完成", "已取消"))


def test_nodetest_window_runs_in_background_and_recommends(app):
    from theme import ACCENT_SOFT

    app.nodetest_tools = _node_tools()
    app.open_nodetest()
    win = app.nodewin
    assert win is not None and win.thread is not None
    assert _wait(app, lambda: _done(win))
    assert win.scroll.winfo_ismapped()
    assert "Rithmic 网关" not in [r[0] for r in win.table_text()]
    rows = win.table_text()
    assert rows[0][:2] == ["节点", "地址"] and rows[0][6] == "TCP 6450"
    assert [r[0] for r in rows[1:]] == ["R2", "F2", "E2", "T2"]
    assert rows[1][8].startswith("推荐") and "可能被代理" in rows[1][8]
    assert rows[2][2:8] == ["20", "20", "20", "0%", "21 ms", "22.1"]
    assert rows[4][7] == "不可用"
    best_cells = [c for c in win.table.winfo_children() if int(c.grid_info()["row"]) == 1]
    assert all(c.cget("bg") == ACCENT_SOFT for c in best_cells)
    assert win.best.cget("text") == "推荐节点：R2（65.21.32.251）"
    assert win.reason.cget("text").startswith("原因：平均 ping 10 ms")
    assert "结果可能被代理/TUN 干扰" in win.notes.cget("text")
    assert str(win.rerun.cget("state")) == "normal"
    body = app.page_body.get("1.0", "end")
    assert "上次节点测速" in body and "推荐 R2（65.21.32.251）" in body
    import nodetest

    assert nodetest.load_last()["best"] == "R2"
    win.close()
    assert app.nodewin.closed


def test_nodetest_window_is_cancelled_on_close(app):
    slow = threading.Event()
    saved = []
    app.nodetest_tools = _node_tools(slow=slow, saved=saved, mode="all")
    assert app.root.bind("<Control-t>") and app.root.bind("<Control-T>")
    app.open_nodetest()
    win = app.nodewin
    assert win is not None
    assert _wait(app, lambda: any(s.startswith("ping") for s in win.stages))
    assert str(win.rerun.cget("state")) == "disabled"
    app.open_nodetest()
    assert app.nodewin is win
    app.cancel()
    assert win.closed and win.cancel_event.is_set()
    win.thread.join(timeout=3)
    assert not win.thread.is_alive()
    assert saved == []


def test_nodetest_all_mode_runs_atas_then_rithmic_gateways(app):
    import nodetest

    saved = []
    app.nodetest_tools = _node_tools(saved=saved, mode="all", rithmic_full=True)
    app.open_nodetest()
    win = app.nodewin
    assert _wait(app, lambda: _done(win))
    assert win.report is not None and win.rreport is not None
    assert win.scroll.winfo_ismapped()
    rows = win.table_text()
    names = [r[0] for r in rows]
    assert "ATAS 节点" in names and "Rithmic 网关" in names and "dxFeed 服务器" in names
    rith_start = names.index("Rithmic 网关")
    rith_rows = [r for r in rows[rith_start + 1:] if r[0] and r[0] != "节点"]
    assert rith_rows[0][0] == "Beta" and rith_rows[0][7] == "25" and "可达 2/3" in rith_rows[0][8]
    assert "推荐" in rith_rows[0][8]
    assert rith_rows[1][0] == "Alpha" and rith_rows[1][7] == "40"
    assert not any("ritpz90009" in c for r in rows for c in r)
    win.show_all.set(True)
    win._paint_table()
    flat = " | ".join(c for r in win.table_text() for c in r)
    assert "许可服务器" in flat and "ritpz90009.rithmic.com:56000" in flat and "DNS 解析失败" in flat
    assert "域名服务器" in flat and "ritpz01004.01.rithmic.com:65000 → 203.0.113.3" in flat
    assert "100 ms" in flat
    best = win.best.cget("text")
    assert "推荐节点：R2（65.21.32.251）" in best and "推荐 Rithmic 网关：Beta（ritpz90002.rithmic.com:63100）" in best
    assert "DNS 解析失败：ritpz90009.rithmic.com" in win.notes.cget("text")
    assert len(saved) == 1 and saved[0][0] is win.report and saved[0][1] is win.rreport and saved[0][2] is win.dreport
    dx_start = names.index("dxFeed 服务器")
    dx_rows = [r for r in rows[dx_start + 1:] if r[0] and r[0] != "节点"]
    assert dx_rows[0][0] == "dxLink RT" and dx_rows[0][6] == "TLS 500 ms" and dx_rows[0][8].startswith("推荐")
    ttp = next(r for r in dx_rows if r[0] == "TTP HTTPS")
    assert ttp[7] == "不推荐" and "TLS 被对端重置" in ttp[8]
    assert "推荐 dxFeed 行情口：dxLink RT（get-prod-dxlink-rt.dxfeed.com:443）" in best
    assert "dxFeed：get-prod-dxlink-rt.dxfeed.com:443 TLS 握手中位 500 ms" in win.reason.cget("text")
    assert "Auth 连不上" in win.notes.cget("text")
    body = app.page_body.get("1.0", "end")
    assert "推荐 R2（65.21.32.251）" in body and "Rithmic 推荐网关 Beta" in body and "dxFeed 推荐 dxLink RT" in body
    assert str(win.mode_buttons[0].cget("state")) == "normal"
    win.mode.set("rithmic")
    win._mode_changed()
    win.start()
    assert _wait(app, lambda: _done(win))
    assert win.scroll.winfo_ismapped()
    assert "ATAS 节点" not in [r[0] for r in win.table_text()]
    assert win.report is None and win.rreport is not None
    assert saved[1][0] is None
    data = nodetest.merge_last(nodetest.merge_last(None, *saved[0]), *saved[1])
    assert data["best"] == "R2" and data["rithmic"]["best"] == "Beta" and data["dxfeed"]["best"] == "dxLink RT"
    win.close()


def test_nodetest_rithmic_fast_mode_and_click_expand(app):
    app.nodetest_tools = _node_tools(mode="rithmic", rithmic_full=False)
    app.open_nodetest()
    win = app.nodewin
    assert _wait(app, lambda: _done(win))
    assert win.rreport.brokers_only is True and win.rreport.targets == 2
    assert "快速模式" in win.reason.cget("text")
    win._toggle_gateway("Beta")
    flat = " | ".join(c for r in win.table_text() for c in r)
    assert "ritpz90002.rithmic.com:63100 → 203.0.113.2" in flat
    assert "ritpz90001.rithmic.com:63100 → 203.0.113.1" not in flat
    win.close()


def test_nodetest_rithmic_fake_ip_is_flagged(app):
    dns = {"ritpz90001.rithmic.com": "198.18.0.7", "ritpz90002.rithmic.com": "203.0.113.2",
           "ritpz01004.01.rithmic.com": "203.0.113.3", "ritpz90009.rithmic.com": "203.0.113.3"}
    app.nodetest_tools = _node_tools(mode="rithmic", dns=dns)
    app.open_nodetest()
    win = app.nodewin
    assert _wait(app, lambda: _done(win))
    rows = win.table_text()
    alpha = next(r for r in rows if r[0] == "Alpha")
    assert "⚠ 可能被代理" in alpha[8]
    win.show_all.set(True)
    win._paint_table()
    flat = " | ".join(c for r in win.table_text() for c in r)
    assert "ritpz90001.rithmic.com:63100 → 198.18.0.7" in flat
    notes = win.notes.cget("text")
    assert "结果可能被代理/TUN 干扰" in notes and "198.18.0.0/15" in notes and "*.rithmic.com" in notes
    win.close()


def test_nodetest_dxfeed_mode_only_tests_dxfeed(app):
    saved = []
    app.nodetest_tools = _node_tools(saved=saved, mode="dxfeed")
    app.open_nodetest()
    win = app.nodewin
    assert _wait(app, lambda: _done(win))
    assert win.report is None and win.rreport is None and win.dreport is not None
    rows = win.table_text()
    names = [r[0] for r in rows]
    assert "ATAS 节点" not in names and "Rithmic 网关" not in names
    assert rows[0][6] == "TCP/TLS" and rows[1][0] == "dxLink RT"
    assert win.best.cget("text") == "推荐 dxFeed 行情口：dxLink RT（get-prod-dxlink-rt.dxfeed.com:443）"
    assert len(saved) == 1 and saved[0][0] is None and saved[0][1] is None and saved[0][2] is win.dreport
    win.close()


def test_latency_feed_shown_next_to_latency(app):
    import watch

    snap = watch.blank_snapshot()
    snap.update(median=684, latency_source="log", latency_feed="dxFeed prop Data", latency_feed_kind="dxFeed",
                latency_at="09:11:00", latency_age=30.0, normal=True)
    app.snap = snap
    app._paint()
    assert app.lat_caption.cget("text") == "dxFeed 延迟"
    body = app.page_body.get("1.0", "end")
    assert "行情源" in body and "dxFeed（dxFeed prop Data）" in body
    assert "没有 Rithmic 日志（行情源 dxFeed）" in app.foot.cget("text")
    app.snap = watch.blank_snapshot()
    app._paint()
    assert app.lat_caption.cget("text") == "延迟"
    assert "未知（还没有带名字的延迟记录）" in app.page_body.get("1.0", "end")


def test_live_last_peak_shown(app):
    import watch

    snap = watch.blank_snapshot()
    snap.update(
        median=684, last=95, peak=210, latency_source="live",
        latency_feed="dxFeed prop Data", latency_feed_kind="dxFeed", latency_at="09:11:00",
    )
    app.snap = snap
    app._paint()
    assert app.lat_caption.cget("text") == "dxFeed 延迟"
    assert "684 ms" in app.lat_value.cget("text")
    assert "最后一笔 95 ms" in app.lat_value.cget("text")
    assert "峰值 210 ms" in app.lat_value.cget("text")
    body = app.page_body.get("1.0", "end")
    assert "最后一笔" in body and "95 ms" in body
    assert "峰值" in body and "210 ms" in body


def test_dual_sources_shown(app):
    import watch

    snap = watch.blank_snapshot()
    snap.update(
        median=108, latency_source="live", latency_feed="TheTradingPit dxFeed", latency_feed_kind="dxFeed",
        latency_feed_from="live", latency_at="11:16:47",
        sources=[
            {"feed": "TheTradingPit dxFeed", "kind": "dxFeed", "market": 108, "last": None, "peak": None},
            {"feed": "Rithmic[Apex]", "kind": "Rithmic", "market": 571, "last": None, "peak": None},
        ],
    )
    app.snap = snap
    app._paint()
    assert app.lat_caption.cget("text") == "行情延迟"
    assert app.lat_value.cget("text") == "dxFeed 108 ms · Rithmic 571 ms"
    body = app.page_body.get("1.0", "end")
    assert "各行情源" in body and "TheTradingPit dxFeed" in body and "Rithmic[Apex]" in body


def test_unnamed_source_shows_unknown(app):
    import watch

    snap = watch.blank_snapshot()
    snap.update(
        median=108, latency_source="live", latency_feed="dxFeed prop Data", latency_feed_kind="dxFeed",
        latency_feed_from="live", latency_at="11:16:47",
        sources=[
            {"feed": "dxFeed prop Data", "kind": "dxFeed", "market": 108, "last": None, "peak": None},
            {"feed": "", "kind": "", "market": 571, "last": None, "peak": None},
        ],
    )
    app.snap = snap
    app._paint()
    assert app.lat_value.cget("text") == "dxFeed 108 ms · 未知 571 ms"
    assert "AX" not in app.lat_value.cget("text")


def test_single_source_caption_unchanged(app):
    import watch

    snap = watch.blank_snapshot()
    snap.update(
        median=109, latency_source="live", latency_feed="dxFeed prop Data", latency_feed_kind="dxFeed",
        latency_at="11:16:47",
        sources=[{"feed": "dxFeed prop Data", "kind": "dxFeed", "market": 109, "last": None, "peak": None}],
    )
    app.snap = snap
    app._paint()
    assert app.lat_caption.cget("text") == "dxFeed 延迟"
    assert app.lat_value.cget("text") == "109 ms"


def test_dxfeed_only_status_word(app):
    import watch

    snap = watch.blank_snapshot()
    snap.update(
        median=95, latency_source="live", latency_feed="dxFeed prop Data", latency_feed_kind="dxFeed",
        dxfeed_only=True,
        sources=[{"feed": "dxFeed prop Data", "kind": "dxFeed", "market": 95, "last": None, "peak": None}],
    )
    app.snap = snap
    app._paint()
    assert app.status_word.cget("text") == "dxFeed 已连接"


# ------------------------------------------------------------ paper-ink-ui 令牌与控件

def test_paper_ink_tokens_locked():
    import theme

    colors = {
        "BG": "#EBE8E1", "SURFACE": "#F6F4EE", "INK": "#161513", "ACCENT": "#243F38",
        "UPDATE": "#8C4620", "OK": "#3A5A47", "MUTED": "#7A756C", "FAINT": "#A8A398",
        "LINE": "#D4CFC5", "HAIR": "#C9C3B8", "ACCENT_SOFT": "#E3E8E5", "SELECT": "#E4E7E1",
        "ON_ACCENT": "#F4F1EA", "ACCENT_HOVER": "#1B322C",
    }
    assert {name: getattr(theme, name) for name in colors} == colors
    assert not hasattr(theme, "PAPER")  # 已改名 ON_ACCENT，不留别名凑第十五色
    assert (theme.CONTROL_H, theme.DETAIL_W, theme.ROW_H) == (34, 300, 56)
    assert (theme.SELECT_BAR_W, theme.HOVER_BAR_W, theme.HAIRLINE_H, theme.SCROLLBAR_W) == (3, 2, 1, 8)
    assert (theme.PAGE_PAD, theme.DETAIL_PAD, theme.DETAIL_WRAP) == (32, 24, 252)
    assert (theme.ROW_PAD_L, theme.ROW_PAD_R, theme.BTN_X, theme.CHIP_X, theme.TOOL_GAP) == (20, 16, 16, 12, 8)
    assert (theme.TYPE_DISPLAY, theme.TYPE_TITLE, theme.TYPE_ROW_NAME) == (26, 15, 11)
    assert (theme.TYPE_BODY, theme.TYPE_CAPTION, theme.TYPE_MONO, theme.TYPE_MONO_DETAIL) == (10, 9, 9, 10)


def test_bare_color_values_only_in_theme():
    import re
    from pathlib import Path

    src = Path(__file__).resolve().parent.parent / "src"
    offenders = []
    for path in sorted(src.glob("*.py")):
        if path.name == "theme.py":
            continue
        for lineno, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            if re.search(r"#[0-9A-Fa-f]{6}\b", line):
                offenders.append(f"{path.name}:{lineno}")
    assert offenders == []


def test_flat_button_types_disabled_and_keyboard(app):
    import theme
    from theme import FlatButton

    clicks = []
    normal = FlatButton(app.root, "普通", command=lambda: clicks.append("n"), fixed_h=34)
    accent = FlatButton(app.root, "主操作", command=lambda: clicks.append("a"), accent=True, fixed_h=34)
    ghost = FlatButton(app.root, "幽灵", command=lambda: clicks.append("g"), ghost=True, fixed_h=34)
    for btn in (normal, accent, ghost):
        btn.pack(side="left")
    app.root.update()
    assert (normal.cget("bg"), normal.cget("fg")) == (theme.SURFACE, theme.INK)
    assert (accent.cget("bg"), accent.cget("fg")) == (theme.ACCENT, theme.ON_ACCENT)
    assert (ghost.cget("bg"), ghost.cget("fg")) == (theme.BG, theme.INK)
    assert normal.winfo_height() == accent.winfo_height() == ghost.winfo_height() == 34
    # 键盘激活：Return/空格已绑定；Windows 上合成按键事件不投递到未激活窗口，
    # 直接触发处理函数验证激活路径（真机 Tab 聚焦后按键走同一处理函数）
    assert accent.bind("<Return>") and accent.bind("<space>")
    accent._key_activate()
    app.root.update()
    assert clicks == ["a"]
    # 真禁用：变淡、不响应键盘、不进 Tab 序、state 兼容读写
    accent.configure(state="disabled")
    assert str(accent.cget("state")) == "disabled"
    assert (accent.cget("bg"), accent.cget("fg")) == (theme.SELECT, theme.FAINT)
    assert int(accent.cget("takefocus")) == 0
    accent._key_activate()
    app.root.update()
    assert clicks == ["a"]
    accent.configure(state="normal")
    assert str(accent.cget("state")) == "normal"
    assert accent.cget("bg") == theme.ACCENT


def test_main_window_paper_ink_layout(app):
    import theme
    import uistate

    app.root.update()
    control_h = uistate.scale(theme.CONTROL_H, app.dpi)
    # 控件等高：节点测速按钮与来源芯片同取 controlH
    assert app.test_btn.winfo_height() == control_h
    assert app.chip_box.winfo_height() == control_h
    # 页边距 space.page=32，书页容器与页脚同左基准线
    assert app.body.winfo_x() == theme.PAGE_PAD
    assert app.foot.winfo_x() == theme.PAGE_PAD
    assert app.body.cget("highlightbackground") == theme.LINE
    # 册页定宽 size.detail（按 DPI 缩放），列表拿剩余宽度
    assert app.page.winfo_width() == uistate.scale(theme.DETAIL_W, app.dpi)
    assert app.list.winfo_width() > app.page.winfo_width()
    # 选中行 accent 竖条存在（Canvas 上有 ACCENT 填充矩形）
    fills = {app.list.itemcget(item, "fill") for item in app.list.find_all()}
    assert theme.ACCENT in fills and theme.SELECT in fills


def test_nodewin_paper_ink_layout(app):
    import theme
    import uistate

    app.nodetest_tools = _node_tools()
    app.open_nodetest()
    win = app.nodewin
    assert _wait(app, lambda: _done(win))
    app.root.update()
    control_h = uistate.scale(theme.CONTROL_H, app.dpi)
    # 一屏一个实心 accent：重新测速 accent 型，关闭普通型，两者等高
    assert win.rerun.winfo_height() == win.close_btn.winfo_height() == control_h
    assert (win.rerun.cget("bg"), win.rerun.cget("fg")) == (theme.ACCENT, theme.ON_ACCENT)
    assert (win.close_btn.cget("bg"), win.close_btn.cget("fg")) == (theme.SURFACE, theme.INK)
    # Quiet 滚动条与书页式结果区外框
    assert str(win.vbar.cget("style")) == "Quiet.Vertical.TScrollbar"
    assert win.scroll.cget("highlightbackground") == theme.LINE
    assert win.scroll.winfo_x() == theme.PAGE_PAD
    win.close()
