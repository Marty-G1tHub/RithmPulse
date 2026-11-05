"""dxFeed 服务器（1.0.7）：内置在程序里，不读任何外部配置文件。

来源：ATAS 连 dxFeed（TheTradingPit / Volumetrica prop 数据）时日志里出现的地址，身份按 DNS、PTR 和证书核对过。
只含公开的主机名、IP 和端口，没有账号、令牌或任何用户数据。

每项：(名称, 主机, 端口, 测法, 用途, 说明)
- 测法 tls：TCP 握手 + TLS 握手（SNI = 主机名），只握手，不发 HTTP 请求，也不订阅行情
- 测法 tcp：只测 TCP 握手
- 用途 market 是行情口，参与推荐；info / auth 只作参考（合约表、登录），不参与推荐
"""
from __future__ import annotations

NODES: tuple[tuple[str, str, int, str, str, str], ...] = (
    ("dxLink RT", "get-prod-dxlink-rt.dxfeed.com", 443, "tls", "market", "dxFeed 生产 dxLink 实时行情（美东 AWS）"),
    ("IPF", "get-prod-ipf.dxfeed.com", 443, "tls", "info", "dxFeed 合约表（CloudFront），不是实时行情"),
    ("Auth", "authdxfeed.volumetricatrading.com", 443, "tls", "auth", "Volumetrica 登录（Cloudflare），不是行情"),
    ("TTP HTTPS", "trading-dxfeed.thetradingpit.com", 443, "tls", "market", "TheTradingPit 的 dxFeed 入口（法兰克福 AWS）"),
    ("TTP FRA 6450", "54.93.62.212", 6450, "tcp", "market", "TheTradingPit 法兰克福 QD 行情口，常超时"),
)

# 出现 fake-ip 时建议设为直连的域名后缀（只是提示，程序不改任何代理或路由规则）
DIRECT_HINT = ("*.dxfeed.com", "*.thetradingpit.com", "*.volumetricaprop.com", "*.volumetricatrading.com")
