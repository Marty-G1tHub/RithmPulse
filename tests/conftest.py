"""测试在 Windows 上直接跑；在 Linux/macOS 上用一个假的 winproc 顶替 Win32 调用。

日志夹具全部是合成数据：主机名用 example.invalid，地址用 192.0.2.0/24（RFC 5737 文档段）。
"""
from __future__ import annotations

import os
import sys
import types
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

if os.name != "nt":
    fake = types.ModuleType("winproc")
    fake.CREATE_NO_WINDOW = 0
    fake.running = set()
    fake.mutexes = set()
    fake.process_running = lambda name: name.lower() in fake.running
    fake.mutex_exists = lambda name: name in fake.mutexes
    fake.create_single_mutex = lambda name: object()
    fake.focus_window = lambda title: None
    sys.modules["winproc"] = fake

import pytest  # noqa: E402

HOST = "md01.example.invalid"
PEER = "192.0.2.10"


def alert(kind: str, code: str, msg: str = "", stamp: str = "2026-01-05 09:00:00") -> str:
    return f"{stamp} AlertInfo : ||{msg}|{code}|{kind}|\n"


def login_block() -> str:
    text = f"REngineParams::DmnSrvrAddr : {HOST}:65000~backup.example.invalid:65000\n"
    text += f"2026-01-05 09:00:00 login_agent_tp_md : Peer Address : {PEER}({PEER}):443\n"
    for kind in ("MarketData", "Repository", "TradingSystem", "PnL"):
        text += alert(kind, "ConnectionOpened") + alert(kind, "LoginComplete")
    text += alert("Repository", "ConnectionClosed")
    return text


@pytest.fixture(autouse=True)
def _isolate_temp(tmp_path, monkeypatch):
    """每个测试的 %TEMP% 都指向自己的临时目录，诊断日志不会落进仓库。"""
    monkeypatch.setenv("TEMP", str(tmp_path))
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "local"))


@pytest.fixture
def tree(tmp_path, monkeypatch):
    appdata = tmp_path / "appdata"
    rdir = appdata / "ATAS X" / "Connectors" / "Rithmic"
    adir = appdata / "ATAS X" / "Logs"
    rdir.mkdir(parents=True)
    adir.mkdir(parents=True)
    monkeypatch.setenv("APPDATA", str(appdata))
    monkeypatch.setenv("TEMP", str(tmp_path))
    return types.SimpleNamespace(root=tmp_path, rlog=rdir, app=adir, live=tmp_path / "ATASX-rithmic-live.txt")
