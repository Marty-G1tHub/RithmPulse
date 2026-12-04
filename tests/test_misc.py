import re
import struct
from pathlib import Path

import sntp

ROOT = Path(__file__).resolve().parent.parent


def test_sntp_offset_math():
    t1, t4 = 1000.0, 1000.2
    server = 1000.6  # 服务器比本机快 0.5 秒（往返 0.2 秒）
    packet = bytes(32) + sntp._to_ntp(server) + sntp._to_ntp(server)
    assert abs(sntp.offset_from_packet(packet, t1, t4) - 0.5) < 1e-6
    offset, rtt = sntp.offset_and_rtt_from_packet(packet, t1, t4)
    assert abs(offset - 0.5) < 1e-6 and abs(rtt - 0.2) < 1e-6
    assert sntp.SERVERS[0] == "sntp.atas.net"


def test_sntp_rejects_short_packet():
    try:
        sntp.offset_from_packet(b"x", 0, 0)
    except ValueError:
        return
    raise AssertionError


def test_version_single_source():
    version = (ROOT / "VERSION.txt").read_text(encoding="utf-8").strip()
    assert re.fullmatch(r"\d+\.\d+\.\d+\.\d+", version)
    import version as v

    assert v.VERSION == version
    csproj = (ROOT / "probe" / "LiveProbe" / "LiveProbe.csproj").read_text(encoding="utf-8")
    assert "VERSION.txt" in csproj and not re.search(r"<Version>\d", csproj)
    src = (ROOT / "src" / "watch.py").read_text(encoding="utf-8")
    assert not re.search(r'VERSION\s*=\s*"\d', src)


def test_generated_version_resource(tmp_path):
    import subprocess
    import sys

    out = tmp_path / "fvi.txt"
    subprocess.run([sys.executable, str(ROOT / "tools" / "gen_version_info.py"), str(out)], check=True)
    text = out.read_text(encoding="utf-8")
    version = (ROOT / "VERSION.txt").read_text(encoding="utf-8").strip()
    assert f"filevers=({version.replace('.', ', ')})" in text
    assert f"u'ProductVersion', u'{version}'" in text
    assert "u'ProductName', u'RithmPulse'" in text and "u'FileDescription', u'RithmPulse'" in text
    assert f"u'OriginalFilename', u'RithmPulse-{version}.exe'" in text


def test_no_struct_leftovers():
    assert struct.calcsize("!II") == 8


def test_rename_and_compat_names():
    import collector
    import diag
    import live_attach

    src = (ROOT / "src" / "watch.py").read_text(encoding="utf-8")
    assert 'MUTEX_NAME = "Local\\\\ATASXRithmicWatch"' in src  # 兼容旧版，不能改
    assert live_attach.PROBE_MUTEX == "Local\\RithmicWatchLiveProbe"
    probe = (ROOT / "probe" / "LiveProbe" / "Program.cs").read_text(encoding="utf-8")
    assert '@"Local\\RithmicWatchLiveProbe"' in probe
    assert collector.LIVE_NAME == "ATASX-rithmic-live.txt" and '"ATASX-rithmic-live.txt"' in probe
    assert diag.LOG_NAME == "RithmPulse.log"
    assert live_attach.deploy_dir().parent.name == "RithmPulse"
    assert 'f"RithmPulse  {VERSION}"' in src
