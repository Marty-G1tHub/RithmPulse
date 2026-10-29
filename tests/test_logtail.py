import time

import parse
from conftest import login_block
from logtail import LogTail


def test_incremental_and_partial_line(tmp_path):
    path = tmp_path / "a.log"
    path.write_bytes(b"one\ntw")
    tail = LogTail(path)
    assert tail.read_new() == (["one"], False)
    with open(path, "ab") as handle:
        handle.write(b"o\nthree\n")
    assert tail.read_new() == (["two", "three"], False)
    assert tail.read_new() == ([], False)


def test_truncation_resets(tmp_path):
    path = tmp_path / "a.log"
    path.write_text("aaaa\nbbbb\n")
    tail = LogTail(path)
    tail.read_new()
    path.write_text("c\n")
    lines, reset = tail.read_new()
    assert reset and lines == ["c"]


def test_missing_file(tmp_path):
    assert LogTail(tmp_path / "nope").read_new() == ([], False)


def test_login_kept_after_megabytes_of_noise(tmp_path):  # S1
    path = tmp_path / "rlogs_20260105090000.000"
    path.write_text(login_block())
    tail = LogTail(path)
    state = parse.RlogState()
    for line in tail.read_new()[0]:
        state.feed(line)
    with open(path, "a") as handle:
        for i in range(20000):
            handle.write(f"2026-01-05 10:00:00 heartbeat noise line {i:06d} ......................\n")
    assert path.stat().st_size > 1_000_000
    start = time.perf_counter()
    for line in tail.read_new()[0]:
        state.feed(line)
    assert time.perf_counter() - start < 2.0
    assert parse.overall(state.to_dict()["plants"]) == ("已连接", "ok")
    # 之后的轮询没有新数据，不应再读文件
    assert tail.read_new() == ([], False)


def test_utf8_and_invalid_bytes(tmp_path):
    path = tmp_path / "a.log"
    path.write_bytes("中文\n".encode() + b"\xff\xfe bad\n")
    lines, _ = LogTail(path).read_new()
    assert lines[0] == "中文" and "bad" in lines[1]
