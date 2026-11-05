"""纯解析：Rithmic rlog、ATAS app 日志、LiveProbe 写出的 live 文件。

这里没有文件 IO，也没有缓存。日志按行喂进状态机（RlogState / AppState），
由 logtail.LogTail 负责增量读取。这样状态从文件头一路累积，
不会因为只读尾部而丢掉只写一次的登录事件（1.0 修复 S1）。
"""
from __future__ import annotations

import re
from datetime import datetime, timedelta

# 与 Rithmic 日志里的连接名一致，不另做意译。
PLANTS = ("Market Data", "Repository", "Trading System", "PnL")
ALERT_PLANT = {
    "Repository": "Repository",
    "MarketData": "Market Data",
    "TradingSystem": "Trading System",
    "PnL": "PnL",
}
STATUS_WORD = {
    "ConnectionOpened": "已打开",
    "LoginComplete": "已登录",
    "LoginFailed": "登录失败",
    "ConnectionBroken": "连接中断",
    "ConnectionClosed": "已关闭",
    "QuietHeartbeat": "心跳中断",
}
BAD = {"LoginFailed", "ConnectionBroken", "QuietHeartbeat"}
ADDR_LABEL = {
    "DmnSrvrAddr": "域名服务器",
    "LicSrvrAddr": "许可",
    "LocBrokAddr": "本地经纪",
    "LoggerAddr": "日志",
}

ALERT_RE = re.compile(r"AlertInfo : \|\|([^|]*)\|([^|]*)\|([^|]*)\|")
# 括号里的解析地址可有可无；IPv6 可能带方括号（1.0 修复 G7）。
PEER_RE = re.compile(r"(\S+) : Peer Address : (\[[0-9A-Fa-f:.]+\]|[0-9A-Fa-f:.]+?)(?:\([^)]*\))?:(\d+)\b")
ADDR_RE = re.compile(r"REngineParams::(DmnSrvrAddr|LicSrvrAddr|LocBrokAddr|LoggerAddr) : (\S+)")
SUB_RE = re.compile(r"subscribe\(\) : in \(([^|]+)\|")
# 实盘与模拟盘的服务器名都要认（1.0 修复 G6）。
SERVER_RE = re.compile(r"Server: (Rithmic[^.|\r\n]*)\. ([^.|\r\n]+)", re.IGNORECASE)
# 1.0.7：ATAS 的延迟行带着连接器名，例如 "Latency manager: dxFeed prop Data market data latency: ..."
FEED_RE = re.compile(r"Latency manager: (.+?) market data latency")
LAT_RE = re.compile(
    r"^(\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}).*market data latency(?: back to normal)?: "
    r"median (\d+) ms(?:, peak (\d+) ms|, peak was (\d+) ms)"
)
STAMP_FMT = "%Y-%m-%d %H:%M:%S"
RLOG_NAME_RE = re.compile(r"^(rlogs_(\d{14})\S*?)\.(\d{3})$")


def plant_of_agent(agent: str) -> str | None:
    name = agent.lower()
    if "repository" in name:
        return "Repository"
    if "pnl" in name:
        return "PnL"
    if "_op_" in name or "login_agent_op" in name:
        return "Trading System"
    if "tp_" in name:
        return "Market Data"
    return None


def first_host(value: str) -> str:
    return value.split("~", 1)[0].strip()


def blank_plants() -> dict:
    return {
        name: {"status": "等待", "code": "", "reason": "", "peer": "", "port": "", "agent": ""}
        for name in PLANTS
    }


def line_stamp(line: str) -> datetime | None:
    if len(line) < 19:
        return None
    try:
        return datetime.strptime(line[:19], STAMP_FMT)
    except ValueError:
        return None


class RlogState:
    """rlog 事件流的累积状态。一行一行喂，任何时候都可以取快照。"""

    def __init__(self) -> None:
        self.plants = blank_plants()
        self.addrs: dict[str, str] = {}
        self.subscribed: list[str] = []
        self._subs: set[str] = set()

    def feed(self, line: str) -> None:
        if "REngineParams::" in line:
            addr = ADDR_RE.search(line)
            if addr:
                self.addrs[addr.group(1)] = addr.group(2).strip()
                return
        if "Peer Address" in line:
            peer = PEER_RE.search(line)
            if peer:
                plant = plant_of_agent(peer.group(1))
                if plant:
                    item = self.plants[plant]
                    item["peer"] = peer.group(2).strip("[]")
                    item["port"] = peer.group(3)
                    item["agent"] = peer.group(1)
                return
        if "AlertInfo" in line:
            alert = ALERT_RE.search(line)
            if alert:
                self._alert(alert.group(1), alert.group(2), alert.group(3))
                return
        if "subscribe()" in line:
            sub = SUB_RE.search(line)
            if sub and sub.group(1) not in self._subs:
                self._subs.add(sub.group(1))
                self.subscribed.append(sub.group(1))

    def _alert(self, message: str, code: str, kind: str) -> None:
        plant = ALERT_PLANT.get(kind)
        if not plant:
            return
        item = self.plants[plant]
        prev = item["code"]
        # Repository 登录完成后会马上关闭，这是正常收尾，不是掉线。
        if code == "ConnectionClosed" and plant == "Repository" and prev == "LoginComplete":
            return
        # 先报故障再关闭时，保留故障原因。
        if code == "ConnectionClosed" and prev in BAD:
            return
        item["code"] = code
        item["status"] = STATUS_WORD.get(code, code or "未知")
        item["reason"] = message.strip() if code in BAD else ""

    def to_dict(self) -> dict:
        return {
            "plants": {k: dict(v) for k, v in self.plants.items()},
            "addrs": dict(self.addrs),
            "subscribed": list(self.subscribed),
        }


def parse_rlog(text: str) -> dict:
    state = RlogState()
    for line in text.splitlines():
        state.feed(line)
    return state.to_dict()


class AppState:
    """ATAS app 日志：服务器名和最近一条行情延迟（只在异常或恢复时才写）。"""

    def __init__(self, not_before: datetime | None = None) -> None:
        self.not_before = not_before
        self.region = ""
        self.median: int | None = None
        self.peak: int | None = None
        self.normal = False
        self.latency_stamp: datetime | None = None
        self.feed_name = ""  # 最近一条延迟行的连接器名（1.0.7）；旧格式没有名字时为空

    def _too_old(self, stamp: datetime | None) -> bool:
        if self.not_before is None:
            return False
        return stamp is None or stamp < self.not_before

    def feed(self, line: str) -> None:
        if "Server:" in line:
            server = SERVER_RE.search(line)
            # 服务器名只在连上时写一次。跨过零点后它还在上一份日志里。
            if server and not self._too_old(line_stamp(line)):
                self.region = server.group(2).strip()
        if "market data latency" not in line:
            return
        lat = LAT_RE.search(line)
        if not lat:
            return
        stamp = datetime.strptime(lat.group(1), STAMP_FMT)
        if self._too_old(stamp):
            return
        if self.latency_stamp is not None and stamp < self.latency_stamp:
            return
        self.median = int(lat.group(2))
        peak_text = lat.group(3) or lat.group(4)
        self.peak = int(peak_text) if peak_text else None
        self.normal = "back to normal" in line
        self.latency_stamp = stamp
        name = FEED_RE.search(line)
        self.feed_name = name.group(1).strip() if name else ""

    def to_dict(self) -> dict:
        return {
            "region": self.region,
            "median": self.median,
            "peak": self.peak,
            "normal": self.normal,
            "latency_stamp": self.latency_stamp,
            "feed": self.feed_name,
        }


def parse_app(text: str, not_before: datetime | None = None) -> dict:
    state = AppState(not_before)
    for line in text.splitlines():
        state.feed(line)
    return state.to_dict()


# LiveProbe 写出的一行：
# stamp \t market \t orders \t state \t seq \t changed_age_ms [\t feed \t last \t peak] \n
# 前 6 列是 1.0–1.0.7 的格式；1.0.8 末尾追加连接器名、最后一笔、峰值（读不到留空）。
# 解析端：≥6 列且前 6 列合法即认；旧 6 列与新 9 列都通。
# 1.0.9：一个行情源一行，主读数写在最后一行（旧监视器只读最后一行）；同一次写入 seq 相同。
LIVE_STATES = {"ok", "stale", "zero", "scanning", "no_atas", "access_denied", "not_found", "error", "incompatible"}


def parse_live_line(line: str) -> dict | None:
    """一行实时读数。不合法返回 None。feed 只收白名单连接器名（1.0.9），AX 这类误认名当作没有。"""
    parts = line.split("\t")
    if len(parts) < 6:
        return None
    stamp, market_s, orders_s, state, seq_s, age_s = (p.strip() for p in parts[:6])
    feed = parts[6].strip() if len(parts) > 6 else ""
    last_s = parts[7].strip() if len(parts) > 7 else ""
    peak_s = parts[8].strip() if len(parts) > 8 else ""
    if state not in LIVE_STATES:
        return None
    try:
        seq = int(seq_s)
        changed_age_ms = int(age_s) if age_s else None
        market = _ms(market_s)
        orders = _ms(orders_s)
        last = _ms(last_s) if last_s else None
        peak = _ms(peak_s) if peak_s else None
    except (ValueError, OverflowError):
        return None
    return {
        "stamp": stamp[:19],
        "market": market,
        "orders": orders,
        "state": state,
        "seq": seq,
        "changed_age_ms": changed_age_ms,
        "feed": feed if looks_like_feed(feed) else "",
        "last": last,
        "peak": peak,
    }


def parse_live_lines(text: str) -> list[dict]:
    """1.0.9 多行实时文件：每个行情源一行，主读数在最后一行。只收与最后一行同 seq 的完整行。"""
    if not text.endswith("\n"):
        return []
    rows = [parse_live_line(r) for r in text.rstrip("\r\n").splitlines() if r.strip()]
    if not rows or rows[-1] is None:
        return []
    seq = rows[-1]["seq"]
    return [r for r in rows if r is not None and r["seq"] == seq]


def parse_live_text(text: str) -> dict | None:
    """不完整的行（探针写到一半、乱码）一律返回 None（1.0 修复 G1）。
    返回主读数（最后一行）；1.0.9 起 "sources" 里是同一次写入的全部行（含主读数，主读数在最后）。
    兼容旧 6 列 / 1.0.8 的 9 列单行。"""
    rows = parse_live_lines(text)
    if not rows:
        return None
    primary = dict(rows[-1])
    primary["sources"] = rows
    return primary


def _ms(text: str) -> int | None:
    if not text:
        return None
    value = float(text)
    if value != value or value in (float("inf"), float("-inf")):
        raise ValueError(text)
    return int(round(value))


def rlog_session_key(name: str) -> tuple[str, int] | None:
    """rlogs_YYYYMMDDhhmmss….NNN → (会话前缀, 轮转序号)。"""
    match = RLOG_NAME_RE.match(name)
    if not match:
        return None
    return match.group(1), int(match.group(3))


def session_start(name: str, created: float | None = None) -> datetime | None:
    """会话起点取 rlog 文件名里的时间。

    文件名的时间不一定是本地时间（1.0 修复 G14）。如果它和文件本地创建时间
    相差整刻钟的倍数且超过 30 分钟，就把差值当成时区偏移，换成本地时间。
    """
    match = re.match(r"^rlogs_(\d{14})", name)
    if not match:
        return None
    digits = match.group(1)
    try:
        start = datetime.strptime(digits, "%Y%m%d%H%M%S")
    except ValueError:
        return None
    if created is not None:
        local = datetime.fromtimestamp(created)
        delta = (local - start).total_seconds()
        # 只接受像时区那样的偏移（±14 小时内的整刻钟）。跨天的差是“文件刚写、名字是旧会话”，
        # 不能当成时区，否则 Windows 上 st_ctime=创建时间时会把 1 月的会话改成今天。
        if 1800 < abs(delta) <= 14 * 3600:
            quarters = round(delta / 900)
            if abs(delta - quarters * 900) <= 120:
                start += timedelta(seconds=quarters * 900)
    return start


def overall(plants: dict) -> tuple[str, str]:
    """返回（文案, 语气）。语气为 bad / ok / ink / muted，由界面映射成颜色。"""
    codes = [plants[name]["code"] for name in PLANTS]
    for name in PLANTS:
        if plants[name]["code"] in BAD:
            return plants[name]["status"], "bad"
    if not any(codes):
        return "等待日志", "muted"
    active = [c for c in codes if c and c != "ConnectionClosed"]
    if not active:
        return "已断开", "muted"
    if all(code == "LoginComplete" for code in codes):
        return "已连接", "ok"
    if "ConnectionClosed" in codes and "LoginComplete" in codes:
        return "部分断开", "bad"
    if "LoginComplete" in codes:
        return "登录中", "ink"
    return "连接中", "ink"


FEED_KEYWORDS = ("dxfeed", "rithmic", "thetradingpit", "prop data")


def feed_kind(name: str) -> str:
    """连接器名归类：dxFeed / Rithmic / 其他名字原样 / 空。TheTradingPit、prop Data 归 dxFeed（1.0.9）。"""
    low = (name or "").lower()
    if "dxfeed" in low or "thetradingpit" in low or "prop data" in low:
        return "dxFeed"
    if "rithmic" in low:
        return "Rithmic"
    return (name or "").strip()


def looks_like_feed(name: str) -> bool:
    """1.0.9：连接器名白名单，与 LiveProbe 的 FeedName.LooksLikeFeed 同一套规则。
    必须含 dxFeed / Rithmic / TheTradingPit / prop Data；AX 这类短码、类型名、Latency*、URL、主机名一律不要。"""
    s = (name or "").strip()
    if not 4 <= len(s) <= 120:
        return False
    low = s.lower()
    if not any(k in low for k in FEED_KEYWORDS):
        return False
    if "latency" in low or "://" in low or any(c in s for c in "\\/`<"):
        return False
    if " " not in s and "." in s:
        return False
    if s.startswith(("OFT.", "ATAS.", "System.")):
        return False
    return not any(ord(c) < 32 for c in s)


def market_down(plants: dict) -> bool:
    """行情连接明确中断或关闭。此时内存里的延迟数不再代表当前（1.0 修复 S2）。"""
    code = plants["Market Data"]["code"]
    return code in BAD or code == "ConnectionClosed"


def format_login(started: datetime | None, now: datetime | None = None) -> str:
    """登陆时长。小时不补零，尚无起点时为破折号。"""
    if started is None:
        return "—"
    seconds = int(((now or datetime.now()) - started).total_seconds())
    seconds = max(seconds, 0)
    hours, rem = divmod(seconds, 3600)
    minutes, secs = divmod(rem, 60)
    return f"{hours}:{minutes:02d}:{secs:02d}"


def format_age(seconds: float | None) -> str:
    if seconds is None:
        return ""
    seconds = max(0, int(seconds))
    if seconds < 60:
        return f"{seconds} 秒前"
    if seconds < 3600:
        return f"{seconds // 60} 分钟前"
    return f"{seconds // 3600} 小时 {seconds % 3600 // 60} 分前"


def percentile(values: list[int], q: float) -> int | None:
    if not values:
        return None
    ordered = sorted(values)
    index = min(len(ordered) - 1, max(0, int(round(q * (len(ordered) - 1)))))
    return ordered[index]
