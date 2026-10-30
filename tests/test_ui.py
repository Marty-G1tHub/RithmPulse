"""1.0.1 界面小问题：滚轮分派、详情页滚动位置保留、左侧列表固定、窗口位置恢复。"""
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
    root.destroy()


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
