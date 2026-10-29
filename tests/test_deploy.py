import os

import live_attach
import pytest


def test_same_hash_not_copied(tmp_path):
    src = tmp_path / "src.exe"
    dst = tmp_path / "d" / "LiveProbe.exe"
    src.write_bytes(b"A" * 100)
    exe, why = live_attach.deploy(src, dst, probe_busy=False)
    assert exe == dst and dst.read_bytes() == src.read_bytes() and why == "已更新"
    assert live_attach.deploy(src, dst, probe_busy=False)[1] == "已是最新"


def test_same_size_different_content_is_replaced(tmp_path):  # S3
    src = tmp_path / "src.exe"
    dst = tmp_path / "LiveProbe.exe"
    dst.write_bytes(b"A" * 100)
    src.write_bytes(b"B" * 100)
    old = dst.stat().st_mtime + 100
    os.utime(dst, (old, old))  # 旧文件反而更新：0.5 会因此跳过
    live_attach.deploy(src, dst, probe_busy=False)
    assert dst.read_bytes() == b"B" * 100


def test_busy_probe_keeps_old(tmp_path):
    src = tmp_path / "src.exe"
    dst = tmp_path / "LiveProbe.exe"
    dst.write_bytes(b"old")
    src.write_bytes(b"new")
    exe, why = live_attach.deploy(src, dst, probe_busy=True)
    assert exe == dst and dst.read_bytes() == b"old" and "旧" in why


def test_replace_failure_falls_back(tmp_path, monkeypatch):
    src = tmp_path / "src.exe"
    dst = tmp_path / "LiveProbe.exe"
    dst.write_bytes(b"old")
    src.write_bytes(b"new")

    def boom(a, b):
        raise PermissionError("in use")

    monkeypatch.setattr(live_attach.os, "replace", boom)
    exe, why = live_attach.deploy(src, dst, probe_busy=False)
    assert exe == dst and dst.read_bytes() == b"old"
    assert not list(tmp_path.glob("*.tmp"))


def test_missing_everything(tmp_path):
    exe, why = live_attach.deploy(tmp_path / "none.exe", tmp_path / "LiveProbe.exe", probe_busy=False)
    assert exe is None and "缺少" in why


@pytest.mark.skipif(os.name == "nt", reason="用假的 winproc 控制 ATAS 是否在运行")
def test_supervisor_backs_off_on_quick_exit(tmp_path, monkeypatch):  # G11
    import winproc

    winproc.running.add("oft.platformx.exe")
    probe = tmp_path / "hooks" / "LiveProbe.exe"
    probe.parent.mkdir()
    probe.write_bytes(b"x")
    monkeypatch.setattr(live_attach, "bundled_probe", lambda: probe)
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "local"))
    spawned = []

    class Dead:
        returncode = 0x80008096

        def __init__(self, args, **kw):
            spawned.append(args)

        def poll(self):
            return self.returncode

    monkeypatch.setattr(live_attach.subprocess, "Popen", Dead)
    sup = live_attach.ProbeSupervisor()
    try:
        assert sup.ensure_running()
        assert spawned[0][1:3] == ["--parent", str(os.getpid())]  # G9
        assert not sup.ensure_running()  # 很快退出 → 进入退避
        assert ".NET 8" in sup.note
        assert not sup.ensure_running()
        assert len(spawned) == 1
    finally:
        winproc.running.discard("oft.platformx.exe")
