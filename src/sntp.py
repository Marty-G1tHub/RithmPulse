"""本机时钟偏移（1.0 新增，对应审查 P5；1.0.11 优先查 ATAS 同源 sntp.atas.net 并过滤高 RTT 样本）。

ATAS 内部通过 sntp.atas.net:123 对时补偿；此处每 10 分钟只读查询一次本机相对 NTP 的偏移，
丢弃往返超过 MAX_RTT 的失真样本，供排查时钟漂移参考。
"""
from __future__ import annotations

import socket
import struct
import threading
import time

NTP_EPOCH = 2208988800
SERVERS = ("sntp.atas.net", "time.windows.com", "pool.ntp.org")
INTERVAL = 600.0
MAX_RTT = 0.5  # 往返超过 500 ms 时路径不对称误差过大，丢弃并换下一个服务器


def _to_ntp(t: float) -> bytes:
    sec = int(t) + NTP_EPOCH
    frac = int((t - int(t)) * (1 << 32)) & 0xFFFFFFFF
    return struct.pack("!II", sec, frac)


def _from_ntp(data: bytes) -> float:
    sec, frac = struct.unpack("!II", data)
    return sec - NTP_EPOCH + frac / (1 << 32)


def offset_and_rtt_from_packet(packet: bytes, t1: float, t4: float) -> tuple[float, float]:
    """返回 (偏移秒, 往返秒)。正偏移表示本机慢。"""
    if len(packet) < 48:
        raise ValueError("short packet")
    t2 = _from_ntp(packet[32:40])
    t3 = _from_ntp(packet[40:48])
    offset = ((t2 - t1) + (t3 - t4)) / 2.0
    rtt = (t4 - t1) - (t3 - t2)
    return offset, rtt


def offset_from_packet(packet: bytes, t1: float, t4: float) -> float:
    """标准 NTP 偏移：((t2 - t1) + (t3 - t4)) / 2，单位秒。正数表示本机慢。"""
    return offset_and_rtt_from_packet(packet, t1, t4)[0]


def query(host: str, timeout: float = 2.0, max_rtt: float = MAX_RTT) -> float:
    request = b"\x23" + 39 * b"\0"  # LI=0, VN=4, Mode=3 (client)
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
        sock.settimeout(timeout)
        t1 = time.time()
        sock.sendto(request + _to_ntp(t1), (host, 123))
        packet, _ = sock.recvfrom(512)
        t4 = time.time()
    offset, rtt = offset_and_rtt_from_packet(packet, t1, t4)
    if rtt < 0 or rtt > max_rtt:
        raise ValueError(f"rtt out of range: {rtt:.3f}s")
    return offset


class ClockMonitor:
    def __init__(self) -> None:
        self.offset_ms: int | None = None
        self.server = ""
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
                    self.server = host
                    break
                except (OSError, ValueError, struct.error):
                    continue
            self._stop.wait(INTERVAL)
