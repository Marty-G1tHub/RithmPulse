"""由 Rithmic 网关的 connection_params 文件生成 src/rithmic_nodes.py（内置在 exe 里，不需要外部数据文件）。

用法：
    python tools/gen_rithmic_nodes.py [参数文件目录]          # 默认 tools/rithmic_params
    python tools/gen_rithmic_nodes.py --check                 # 只检查 src/rithmic_nodes.py 是否最新

只提取：系统名、网关名、文件版本、MML_DOMAIN_NAME、行情登录点名，以及 MML_*_ADDR 里的 host:port。
用户名（USER=）、证书路径等其它内容一律不读；host 只接受 rithmic.com / rithmic.net / theomne.com /
theomne.net 的域名或 IPv4 字面量，遇到别的内容直接报错，避免把敏感信息带进程序。
"""
from __future__ import annotations

import ipaddress
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_DIR = ROOT / "tools" / "rithmic_params"
OUT = ROOT / "src" / "rithmic_nodes.py"

ALLOWED_SUFFIXES = (".rithmic.com", ".rithmic.net", ".theomne.com", ".theomne.net")
# MML_*_ADDR → 角色；没见过的 *_ADDR 用小写键名作角色
ROLES = {
    "MML_LOC_BROK_ADDR": "broker",
    "MML_DMN_SRVR_ADDR": "domain",
    "MML_LIC_SRVR_ADDR": "license",
    "MML_LOGGER_ADDR": "logger",
    "MML_LOC_SRVR_ADDR": "locate",
    "MML_LOG_SRVR_ADDR": "logger",
}
ROLE_ORDER = ("broker", "domain", "license", "locate", "logger")

HEADER_RE = re.compile(r"^(System Name|Gateway Name|File Version)\s*:\s*(.+?)\s*$", re.M)
ADDR_RE = re.compile(r"^\s*\*\s*(MML_[A-Z_]+_ADDR)=(\S+)\s*$", re.M)
DOMAIN_RE = re.compile(r"^\s*\*\s*MML_DOMAIN_NAME=(\S+)\s*$", re.M)
MD_RE = re.compile(r"^\s*\*\s*LoginParams\.sMdCnnctPt\s*:\s*(\S+)", re.M)
HOST_RE = re.compile(r"^[A-Za-z0-9.-]{1,253}$")


def valid_host(host: str) -> bool:
    try:
        ipaddress.IPv4Address(host)
        return True
    except ValueError:
        pass
    host = host.lower()
    return bool(HOST_RE.match(host)) and host.endswith(ALLOWED_SUFFIXES)


def split_addrs(value: str, where: str) -> list[tuple[str, int]]:
    out = []
    for item in value.split("~"):
        host, sep, port = item.strip().rpartition(":")
        if not sep or not port.isdigit() or not 0 < int(port) < 65536 or not valid_host(host):
            raise ValueError(f"{where}: 不认识的地址 {item!r}")
        out.append((host.lower(), int(port)))
    return out


def parse(text: str, where: str = "") -> dict:
    head = dict(HEADER_RE.findall(text))
    if "Gateway Name" not in head:
        raise ValueError(f"{where}: 缺少 Gateway Name")
    endpoints: dict[tuple[str, int], list[str]] = {}
    seen_keys = set()
    for key, value in ADDR_RE.findall(text):  # C++ 段在前；.NET 段内容相同，第一次出现为准
        if key in seen_keys:
            continue
        seen_keys.add(key)
        role = ROLES.get(key, key[4:-5].lower())
        for addr in split_addrs(value, f"{where} {key}"):
            roles = endpoints.setdefault(addr, [])
            if role not in roles:
                roles.append(role)
    if not endpoints:
        raise ValueError(f"{where}: 没有找到 MML_*_ADDR")

    def order(item):
        (_, _), roles = item
        return min(ROLE_ORDER.index(r) if r in ROLE_ORDER else len(ROLE_ORDER) for r in roles)

    items = sorted(endpoints.items(), key=order)  # 稳定排序：同角色保持文件里的顺序
    domain = DOMAIN_RE.search(text)
    md = MD_RE.search(text)
    return {
        "system": head.get("System Name", ""),
        "gateway": head["Gateway Name"],
        "version": head.get("File Version", ""),
        "domain": domain.group(1) if domain else "",
        "md_login": md.group(1) if md else "",
        "endpoints": [(h, p, tuple(sorted(r, key=lambda x: ROLE_ORDER.index(x) if x in ROLE_ORDER else 99)))
                      for (h, p), r in items],
    }


def load_dir(folder: Path) -> list[dict]:
    files = sorted(folder.glob("*connection_params*.txt"))
    if not files:
        raise SystemExit(f"{folder} 里没有 *connection_params*.txt")
    gateways = [parse(f.read_text(encoding="utf-8-sig", errors="replace"), f.name) for f in files]
    names = [g["gateway"] for g in gateways]
    if len(set(names)) != len(names):
        raise SystemExit(f"网关名重复：{names}")
    return sorted(gateways, key=lambda g: g["gateway"].lower())


def render(gateways: list[dict]) -> str:
    systems = sorted({g["system"] for g in gateways})
    versions = sorted({g["version"] for g in gateways})
    lines = [
        '"""Rithmic 网关地址（内置）。由 tools/gen_rithmic_nodes.py 生成，不要手改。',
        "",
        f"来源：{'、'.join(systems)} 的 connection_params 文件（文件版本 {'、'.join(versions)}），共 {len(gateways)} 个网关。",
        "只含公开的服务器地址和端口，不含用户名、密码等信息。",
        '"""',
        "",
        f"SYSTEM = {' / '.join(systems)!r}",
        f"FILE_VERSION = {' / '.join(versions)!r}",
        "",
        "# (网关, 域名, 行情登录点, ((host, port, (角色, ...)), ...))",
        "# 角色：broker = MML_LOC_BROK_ADDR（网关自己的服务器），domain = MML_DMN_SRVR_ADDR，",
        "#       license = MML_LIC_SRVR_ADDR，logger = MML_LOGGER_ADDR",
        "GATEWAYS = (",
    ]
    for g in gateways:
        lines.append(f"    ({g['gateway']!r}, {g['domain']!r}, {g['md_login']!r}, (")
        for host, port, roles in g["endpoints"]:
            lines.append(f"        ({host!r}, {port}, {roles!r}),")
        lines.append("    )),")
    lines.append(")")
    return "\n".join(lines) + "\n"


def main(argv: list[str]) -> int:
    for stream in (sys.stdout, sys.stderr):  # Windows 控制台可能是 cp1252 / gbk，中文输出不能让脚本失败
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(errors="replace")
    check = "--check" in argv
    args = [a for a in argv if a != "--check"]
    folder = Path(args[0]) if args else DEFAULT_DIR
    gateways = load_dir(folder)
    text = render(gateways)
    if check:
        current = OUT.read_text(encoding="utf-8") if OUT.exists() else ""
        if current != text:
            print(f"{OUT} 不是最新的，请运行 python tools/gen_rithmic_nodes.py")
            return 1
        print("rithmic_nodes.py 是最新的")
        return 0
    OUT.write_text(text, encoding="utf-8", newline="\n")
    total = sum(len(g["endpoints"]) for g in gateways)
    unique = len({(h, p) for g in gateways for h, p, _ in g["endpoints"]})
    print(f"写入 {OUT}：网关 {len(gateways)} 个，地址 {total} 条（去重 {unique} 个 host:port）")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
