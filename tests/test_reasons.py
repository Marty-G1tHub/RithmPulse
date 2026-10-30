"""1.0.3：底栏写明实时延迟读不到的原因。探针状态 → live 文件 → collector → 原因 → 底栏。"""
import os

import pytest

import live_attach
import parse
import reasons
import version
from collector import Collector
from test_collector import Clock, write_live

NOW = 1000.0


def snap_of(state="", source="log", sec=None, market_down=False):
    return {"latency_source": source, "probe_state": state, "probe_state_sec": sec, "live_market_down": market_down}


def why(state="", kind="", code=None, text="", since=NOW, variant=version.STANDARD, log="", **kw):
    status = {"kind": kind, "code": code, "text": text, "since": since}
    return reasons.explain(snap_of(state, **kw), status, NOW, variant=variant, ver="1.0.3.0", last_log=log)


def test_live_has_no_reason():
    assert why("ok", source="live") is None


@pytest.mark.parametrize(
    "state, kind, code, key, words",
    [
        ("", "no_atas", None, "no_atas", ["ATAS 未运行", "OFT.PlatformX.exe"]),
        ("no_atas", "", None, "no_atas", ["ATAS 未运行"]),
        ("access_denied", "starting", None, "access_denied", ["权限不足", "管理员身份运行 RithmPulse"]),
        ("incompatible", "starting", None, "incompatible", ["版本不兼容"]),
        ("not_found", "", None, "not_found", ["没找到延迟对象"]),
        ("zero", "", None, "zero", ["行情未连接"]),
        ("stale", "", None, "stale", ["停滞"]),
        ("", "deploy", None, "deploy", ["探针文件缺失", "杀毒软件"]),
        ("", "spawn", 225, "spawn", ["无法启动", "杀毒软件"]),
        ("", "quick_exit", 1, "quick_exit", ["立即退出", "退出码 1"]),
        ("", "starting", None, "starting", ["正在启动探针"]),
        ("", "", None, "waiting", ["正在连接探针"]),
    ],
)
def test_each_cause_is_distinct(state, kind, code, key, words):
    reason = why(state, kind, code)
    assert reason.key == key
    assert reason.footer.startswith("读不到实时延迟：")
    assert "\n" not in reason.footer and len(reason.footer) <= 60
    for word in words:
        assert word in reason.footer
    assert reason.detail


def test_runtime_missing_points_to_dotnet_build():
    reason = why(kind="runtime", code=0x80008096)
    assert reason.key == "runtime"
    assert "缺少 .NET 8 运行时 x64" in reason.footer
    assert "RithmPulse-1.0.3.0-dotnet.exe" in reason.footer
    assert "0x80008096" in reason.detail
    signed = why(kind="runtime", code=0x80008096 - (1 << 32))
    assert "0x80008096" in signed.detail


def test_runtime_missing_in_bundled_build_does_not_suggest_itself():
    reason = why(kind="runtime", code=0x80008096, variant=version.BUNDLED)
    assert "-dotnet.exe" not in reason.footer and "重新下载" in reason.footer


def test_scanning_shows_elapsed():
    assert "正在扫描 ATAS 内存（已 23 秒）" in why("scanning", sec=23).footer
    assert "已 3 分钟" in why("scanning", sec=200).footer


def test_error_carries_short_exception():
    reason = why("error", log="IOException: The process cannot access the file because it is being used")
    assert reason.footer.startswith("读不到实时延迟：探针出错（IOException: The process")
    assert reason.footer.endswith("…）") and len(reason.footer) <= 70
    assert "being used" in reason.detail
    assert why("error").footer == "读不到实时延迟：探针出错"


def test_market_down_and_probe_state_priority():
    assert why("ok", market_down=True).key == "market_down"
    # 探针活着时它的状态优先于监视器这边的旧记录
    assert why("access_denied", kind="quick_exit", code=1).key == "access_denied"
    # ATAS 没开时最优先
    assert why("scanning", kind="no_atas").key == "no_atas"


def test_starting_turns_into_no_response():
    assert why(kind="starting", since=NOW - 3).key == "starting"
    assert why(kind="starting", since=NOW - 30).key == "no_response"
    assert why(kind="external").key == "no_response"


def test_incompatible_is_a_known_live_state():
    text = "2026-01-05 12:00:00.000\t\t\tincompatible\t7\t\n"
    assert parse.parse_live_text(text)["state"] == "incompatible"


def test_last_line_strips_timestamp(tmp_path):
    log = tmp_path / "ATASX-liveprobe.log"
    reader = reasons.LastLine(log)
    assert reader.read() == ""
    log.write_text("2026-10-30 10:00:00 find 10ms slots=0\n2026-10-30 10:00:01 Win32Exception: Access is denied.\n\n",
                   encoding="utf-8")
    assert reader.read() == "Win32Exception: Access is denied."


@pytest.mark.parametrize(
    "state, key",
    [("scanning", "scanning"), ("incompatible", "incompatible"), ("access_denied", "access_denied"),
     ("zero", "zero"), ("stale", "stale"), ("not_found", "not_found"), ("error", "error"), ("no_atas", "no_atas")],
)
def test_state_propagates_from_live_file_to_footer(tree, state, key):
    """探针写的状态经 collector 解析后，得到对应的底栏原因。"""
    clock = Clock()
    col = Collector(tree.rlog, tree.app, tree.live, clock=clock)
    write_live(tree.live, "" if state != "stale" else 40, state=state, seq=1, age="" if state != "stale" else 90_000)
    col.poll()
    clock.t += 1
    write_live(tree.live, "" if state != "stale" else 40, state=state, seq=2, age="" if state != "stale" else 91_000)
    snap = col.poll()
    assert snap["latency_source"] != "live" and snap["probe_state"] == state
    log = tree.live.parent / "ATASX-liveprobe.log"
    log.write_text("2026-10-30 10:00:01 InvalidOperationException: boom\n", encoding="utf-8")
    reason = reasons.annotate(snap, {"kind": "starting", "since": 0.0}, NOW, reasons.LastLine(log))
    assert reason.key == key and snap["probe_reason"] == key
    assert snap["probe_note"] == reason.footer and snap["probe_detail"] == reason.detail
    if state == "error":
        assert "InvalidOperationException: boom" in snap["probe_note"]


def test_dead_probe_state_is_ignored(tree):
    """序号不走的旧文件不算数：落回监视器这边的原因。"""
    clock = Clock()
    col = Collector(tree.rlog, tree.app, tree.live, clock=clock)
    write_live(tree.live, "", state="access_denied", seq=5)
    col.poll()
    clock.t += 30
    snap = col.poll()
    assert snap["probe_state"] == ""
    assert reasons.annotate(snap, {"kind": "quick_exit", "code": 3}, NOW).key == "quick_exit"


def test_live_value_clears_reason(tree):
    clock = Clock()
    col = Collector(tree.rlog, tree.app, tree.live, clock=clock)
    write_live(tree.live, 40, seq=1)
    col.poll()
    clock.t += 1
    write_live(tree.live, 41, seq=2)
    snap = col.poll()
    assert snap["latency_source"] == "live"
    assert reasons.annotate(snap, {"kind": "starting", "since": 0.0}, NOW) is None
    assert snap["probe_note"] == "" and snap["probe_detail"] == ""


def test_variant_deploy_dirs_do_not_collide(tmp_path, monkeypatch):
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    normal = live_attach.deploy_dir(version.STANDARD)
    bundled = live_attach.deploy_dir(version.BUNDLED)
    assert normal == tmp_path / "RithmPulse" / "hooks"  # 与 1.0.x 相同
    assert bundled == normal / "dotnet" and bundled != normal


def test_exe_names():
    assert version.exe_name("1.0.3.0", version.STANDARD) == "RithmPulse-1.0.3.0.exe"
    assert version.exe_name("1.0.3.0", version.BUNDLED) == "RithmPulse-1.0.3.0-dotnet.exe"
    assert version.VARIANT == version.STANDARD  # 从源码运行


@pytest.mark.skipif(os.name == "nt", reason="用假的 winproc 控制 ATAS 是否在运行")
def test_supervisor_status_kinds(tmp_path, monkeypatch):
    import winproc

    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "local"))
    sup = live_attach.ProbeSupervisor()
    winproc.running.discard("oft.platformx.exe")
    assert not sup.ensure_running()
    assert sup.snapshot_status()["kind"] == "no_atas"
    winproc.running.add("oft.platformx.exe")
    try:
        # 包里没有探针、本地也没部署过 → deploy
        monkeypatch.setattr(live_attach, "bundled_probe", lambda: tmp_path / "missing.exe")
        assert not sup.ensure_running()
        assert sup.snapshot_status()["kind"] == "deploy"

        probe = tmp_path / "LiveProbe.exe"
        probe.write_bytes(b"x")
        monkeypatch.setattr(live_attach, "bundled_probe", lambda: probe)

        def refuse(args, **kw):
            raise OSError(22, "Operation did not complete successfully because the file contains a virus")

        monkeypatch.setattr(live_attach.subprocess, "Popen", refuse)
        sup._next_try = 0
        assert not sup.ensure_running()
        st = sup.snapshot_status()
        assert st["kind"] == "spawn" and "virus" in st["text"]
        assert reasons.explain(snap_of(), st, NOW).key == "spawn"

        class Quick:
            returncode = 1

            def __init__(self, args, **kw):
                pass

            def poll(self):
                return self.returncode

        monkeypatch.setattr(live_attach.subprocess, "Popen", Quick)
        sup._next_try = 0
        assert sup.ensure_running()
        assert sup.snapshot_status()["kind"] == "starting"
        sup.ensure_running()  # 收尸：很快退出
        st = sup.snapshot_status()
        assert st["kind"] == "quick_exit" and st["code"] == 1
    finally:
        winproc.running.discard("oft.platformx.exe")
