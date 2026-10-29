"""本机时钟偏移（1.0 新增，对应审查 P5）。

行情延迟大致是“本机收包时间减去服务器时间戳”，所以本机时钟偏多少，读数就偏多少。
这里每 10 分钟发一次 SNTP 查询，只读，失败就不显示。
"""
from __future__ import annotations

import socket
import struct
import threading
import time

NTP_EPOCH = 2208988800
SERVERS = ("time.windows.com", "pool.ntp.org")
INTERVAL = 600.0


def _to_ntp(t: float) -> bytes:
    sec = int(t) + NTP_EPOCH
    frac = int((t - int(t)) * (1 << 32)) & 0xFFFFFFFF
    return struct.pack("!II", sec, frac)


def _from_ntp(data: bytes) -> float:
    sec, frac = struct.unpack("!II", data)
    return sec - NTP_EPOCH + frac / (1 << 32)


def offset_from_packet(packet: bytes, t1: float, t4: float) -> float:
    """标准 NTP 偏移：((t2 - t1) + (t3 - t4)) / 2，单位秒。正数表示本机慢。"""
    if len(packet) < 48:
        raise ValueError("short packet")
    t2 = _from_ntp(packet[32:40])
    t3 = _from_ntp(packet[40:48])
    return ((t2 - t1) + (t3 - t4)) / 2.0


def query(host: str, timeout: float = 2.0) -> float:
    request = b"\x23" + 39 * b"\0"  # LI=0, VN=4, Mode=3 (client)
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
        sock.settimeout(timeout)
        t1 = time.time()
        sock.sendto(request + _to_ntp(t1), (host, 123))
        packet, _ = sock.recvfrom(512)
        t4 = time.time()
    return offset_from_packet(packet, t1, t4)


class ClockMonitor:
    def __init__(self) -> None:
        self.offset_ms: int | None = None
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._run, name="sntp", daemon=True)

    def start(self) -> None:
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()

    def _run(self) -> None:
        while not self._stop.is_set():
            for host in SERVERS:
                try:
                    self.offset_ms = int(round(query(host) * 1000))
                    break
                except (OSError, ValueError, struct.error):
                    continue
            self._stop.wait(INTERVAL)
