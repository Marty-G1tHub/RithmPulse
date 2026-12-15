import os
import sys

import pytest

from conftest import login_block

tk = pytest.importorskip("tkinter")


def test_check_cli(tmp_path, capsys):
    import watch

    rlog = tmp_path / "rlogs_20260105090000.000"
    rlog.write_text(login_block())
    app = tmp_path / "app_20260105.log"
    app.write_text("2026-01-05 09:00:05 Server: Rithmic Paper Trading. Chicago Area\n")
    assert watch.main(["--check", str(rlog), str(app)]) == 0
    out = capsys.readouterr().out
    assert out.startswith("已连接 Chicago Area")


def test_version_flag(capsys):
    import watch

    assert watch.main(["--version"]) == 0
    assert capsys.readouterr().out.strip() == f"RithmPulse {watch.VERSION}"


def test_blank_snapshot_paints():
    import watch

    try:
        root = tk.Tk()
    except tk.TclError:
        pytest.skip("no display")
    try:
        root.withdraw()
        app = watch.WatchApp(root)
        snap = watch.blank_snapshot()
        snap.update(median=120, latency_source="log", latency_age=90, normal=True, stats={"p50": 1, "p95": 2, "max": 3, "n": 9})
        app.snap = snap
        app._paint()
        assert "正常" in app.lat_value.cget("text")
    finally:
        root.destroy()


@pytest.mark.skipif(os.name != "nt", reason="Windows only")
def test_find_window_by_prefix_skips_invisible():
    import winproc

    class FakeFn:
        def __init__(self, fn):
            self.fn = fn
            self.argtypes = None
            self.restype = None

        def __call__(self, *a):
            return self.fn(*a)

    titles = {1: "RithmPulse hidden", 2: "RithmPulse 1.0.11"}
    visible = {1: False, 2: True}

    class FakeUser32:
        EnumWindows = FakeFn(lambda cb, lp: [cb(h, lp) for h in titles] and True)
        GetWindowTextLengthW = FakeFn(lambda h: len(titles[h]))
        IsWindowVisible = FakeFn(lambda h: visible[h])

        @staticmethod
        def _get_text(h, buf, n):
            buf.value = titles[h]
            return len(titles[h])

        GetWindowTextW = FakeFn(_get_text)

    # EnumWindows 需在回调返回 False 时停；上面简化版会遍历全部，但 found 只被可见窗口设置
    assert winproc._find_window_by_prefix(FakeUser32(), ("RithmPulse",)) == 2
    visible[2] = False
    assert winproc._find_window_by_prefix(FakeUser32(), ("RithmPulse",)) is None


@pytest.mark.skipif(os.name != "nt", reason="Windows only")
def test_winproc_real():
    import winproc

    assert winproc.process_running(os.path.basename(sys.executable))
    assert not winproc.process_running("definitely-not-running-xyz.exe")
    assert not winproc.mutex_exists("Local\\RithmPulseTestNoSuchMutex")
