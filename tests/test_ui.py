"""1.0.1 界面小问题：滚轮分派、详情页滚动位置保留、左侧列表固定、窗口位置恢复。"""
import gc

import pytest

import uistate

# ---------- 纯逻辑（任何平台都跑） ----------


def test_wheel_mouse_notch():
    assert uistate.wheel_steps(0, -120) == (3, 0)  # 向下一格 = 往下滚 3 行
    assert uistate.wheel_steps(0, 240) == (-6, 0)


def test_wheel_touchpad_accumulates():
    pending, total = 0, 0
    for _ in range(15):  # 精确式触摸板：每次 -8，凑满 120 才滚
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
    # 副屏拔掉后坐标在屏幕外：只恢复大小
    assert uistate.restore_geometry("1000x700+2500+50", (760, 520), (1920, 1080), mons) == "1000x700"
    # 左侧副屏（负坐标）还在时照常恢复
    two = [*mons, (-1920, 0, 0, 1080)]
    assert uistate.restore_geometry("1000x700+-1500+50", (760, 520), (1920, 1080), two) == "1000x700+-1500+50"
    # 太小的放大到最小尺寸，太大的收回到屏幕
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


# ---------- 需要 Tk 显示的界面测试 ----------

tk = pytest.importorskip("tkinter")


@pytest.fixture
def app():
    import watch

    try:
        root = tk.Tk()
    except tk.TclError:
        pytest.skip("no display")
    application = watch.WatchApp(root)
    root.minsize(1, 1)  # 测试里要把窗口压矮，Windows 上 minsize 会拦住
    root.geometry("900x600+0+0")
    root.update()
    yield application
    application.cancel()
    win = application.nodewin
    if win is not None and win.thread is not None:
        win.thread.join(timeout=5)
    root.destroy()
    del application, root, win
    # 每个测试都新建一个 Tk；在主线程里回收掉，免得循环垃圾回收碰巧在测速的工作线程里析构 Tcl 解释器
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
    if under is not widget:  # 无桌面的 CI 上指针可能移不过去
        pytest.skip("pointer warp not available")


class _Wheel:
    def __init__(self, delta):
        self.delta = delta


def test_list_never_scrolls(app):
    app.root.geometry("900x420")  # 列表比 4 行矮
    app.root.update()
    app._paint_list()
    _point_at(app, app.list)
    for _ in range(5):
        assert app._wheel(_Wheel(-120)) == "break"
        app.list.yview_scroll(1, "units")  # 即使有人直接滚，也无处可滚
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
    assert before > 0  # 内容确实比可视区长
    for median in range(101, 110):  # 每秒刷新延迟
        app.snap = _long_snapshot(median)
        app._paint()
        app.root.update()
        assert abs(app.page_body.yview()[0] - before) < 0.02
    assert "109 ms" in app.page_body.get("1.0", "end")


def test_text_selection_survives_refresh(app):
    app.snap = _long_snapshot(100)
    app._paint()
    app.page_body.tag_add("sel", "end-3l", "end-1c")  # 选中最后的“已订阅”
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
        app = watch.WatchApp(root, {"selected": 99, "geometry": 5})  # 坏数据不影响启动
        assert app.selected == 0
        app.cancel()
    finally:
        root.destroy()


def test_real_wheel_events(app):
    """真实的 <MouseWheel> 事件：详情栏滚 3 行（不被 Text 默认绑定再滚一遍），列表不动。"""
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
    assert app.page_body.index("@0,0") == "4.0"  # 指针在列表上时详情也不动


def test_footer_states_reason_first(app):
    """1.0.3：回退到日志时，底栏最前面写明实时延迟读不到的原因，详情页给完整说明。"""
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


def _node_tools(slow=None, saved=None, mode="atas", gateways=None, dns=None):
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
    }


def _done(win):
    return win.thread is not None and not win.thread.is_alive() and win.status.cget("text").startswith(("完成", "已取消"))


def test_nodetest_window_runs_in_background_and_recommends(app):
    """1.0.4：节点测速在后台线程里跑，完成后按评分排序、高亮推荐节点、提示代理干扰，详情页记下结果。"""
    from theme import ACCENT_SOFT

    app.nodetest_tools = _node_tools()
    app.open_nodetest()
    win = app.nodewin
    assert win is not None and win.thread is not None
    assert _wait(app, lambda: _done(win))
    assert win.scroll.winfo_ismapped()
    # 1.0.6：共用一张表；只测 ATAS 时表里没有 Rithmic 分区
    assert "Rithmic 网关" not in [r[0] for r in win.table_text()]
    rows = win.table_text()
    assert rows[0][:2] == ["节点", "地址"] and rows[0][6] == "TCP 6450"
    # R2 的 TCP 0.5 ms 虽然评分最低，也照算；但会标出可能被代理干扰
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
    import threading

    slow = threading.Event()
    saved = []
    app.nodetest_tools = _node_tools(slow=slow, saved=saved, mode="all")
    # Windows 上没有焦点时 event_generate 合成的按键不会送达，这里只检查绑定，再直接调用
    assert app.root.bind("<Control-t>") and app.root.bind("<Control-T>")
    app.open_nodetest()
    win = app.nodewin
    assert win is not None
    assert _wait(app, lambda: any(s.startswith("ping") for s in win.stages))
    assert str(win.rerun.cget("state")) == "disabled"
    app.open_nodetest()  # 再按一次只是提到前面，不会再开一个
    assert app.nodewin is win
    app.cancel()  # 关主窗口
    assert win.closed and win.cancel_event.is_set()
    win.thread.join(timeout=3)
    assert not win.thread.is_alive()
    assert saved == []


def test_nodetest_all_mode_runs_atas_then_rithmic_gateways(app):
    """1.0.5：“全部”先测 ATAS 节点，再并发测 Rithmic 网关；按网关分组，推荐网关服务器最快的网关。"""
    import nodetest

    saved = []
    app.nodetest_tools = _node_tools(saved=saved, mode="all")
    app.open_nodetest()
    win = app.nodewin
    assert _wait(app, lambda: _done(win))
    assert win.report is not None and win.rreport is not None
    assert win.scroll.winfo_ismapped()
    rows = win.table_text()
    names = [r[0] for r in rows]
    assert "ATAS 节点" in names and "Rithmic 网关" in names
    # Rithmic 区：Beta 评分 25 排第一，可达 2/3；默认不展开每个地址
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
    assert len(saved) == 1 and saved[0][0] is win.report and saved[0][1] is win.rreport
    # 1.0.7：全部模式第三段是 dxFeed 服务器，推荐最快的行情口；IPF / Auth 不参与推荐
    assert "dxFeed 服务器" in names and saved[0][2] is win.dreport
    dx_start = names.index("dxFeed 服务器")
    dx_rows = [r for r in rows[dx_start + 1:] if r[0] and r[0] != "节点"]
    assert dx_rows[0][0] == "dxLink RT" and dx_rows[0][6] == "TLS 500 ms" and dx_rows[0][8].startswith("推荐")
    ttp = next(r for r in dx_rows if r[0] == "TTP HTTPS")
    assert ttp[7] == "不推荐" and "TLS 被对端重置" in ttp[8]
    assert "推荐 dxFeed 行情口：dxLink RT（get-prod-dxlink-rt.dxfeed.com:443）" in best
    assert "dxFeed：get-prod-dxlink-rt.dxfeed.com:443 TLS 握手平均 500 ms" in win.reason.cget("text")
    assert "Auth 连不上" in win.notes.cget("text")
    body = app.page_body.get("1.0", "end")
    assert "推荐 R2（65.21.32.251）" in body and "Rithmic 推荐网关 Beta" in body and "dxFeed 推荐 dxLink RT" in body
    assert str(win.mode_buttons[0].cget("state")) == "normal"
    # 只测 Rithmic：表格收起，ATAS 的上次结果保留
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


def test_nodetest_rithmic_fake_ip_is_flagged(app):
    """解析到 198.18.0.0/15（fake-ip）的 Rithmic 域名要标出来，提示关 TUN 或设直连。"""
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
    """1.0.7：只测 dxFeed 时不测 ATAS 节点和 Rithmic 网关，结果单独保存。"""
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
    """1.0.7：延迟旁和详情里标出行情源；没有带名字的延迟记录时显示未知。"""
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
    """1.0.8：实时延迟有 last/peak 时主区与详情都展示。"""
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
    """1.0.9：两个行情源并排显示，详情页逐源列出完整名字。"""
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
    """认不出名字的源显示“未知”，不显示 AX。"""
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
    """只有一个源时仍是“dxFeed 延迟”加数值。"""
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
