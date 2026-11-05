# RithmPulse

一个只读的小窗口，盯着 ATAS 里行情连接（Rithmic / dxFeed）的状态和行情延迟。

- **只读**：不改连接设置，不启动、不重启 ATAS，不注入代码
- **不拖慢 ATAS**：探针优先级低于 ATAS，平时每秒只读一个数
- **单文件**：`RithmPulse-<版本>.exe`，双击即用

## 需要

- Windows 10 / 11 x64
- ATAS（使用 Rithmic 和 / 或 dxFeed 行情连接）
- 实时延迟：普通版需要 [.NET 8 运行时](https://dotnet.microsoft.com/download/dotnet/8.0)（x64，装桌面运行时也可以）；`-dotnet` 版自带运行时，不需要安装。读不到实时延迟时会回退到日志值，底栏写明原因

## 使用

## 下载哪个

每个版本的 Release 里有两个单文件 exe，功能完全相同，只差实时延迟探针要不要本机的 .NET：

| 文件 | 大小 | 适合 |
|------|------|------|
| `RithmPulse-<版本>.exe` | 约 12 MB | 已装 .NET 8 运行时 x64 的电脑（装了 ATAS 的电脑一般都有） |
| `RithmPulse-<版本>-dotnet.exe` | 约 42 MB | 没装 .NET 8、不想装，或普通版底栏提示“缺少 .NET 8 运行时 x64” |

拿不准就先用普通版；底栏出现“缺少 .NET 8 运行时 x64”再换 `-dotnet` 版。两个版本可以放在一起，探针部署到不同目录，互不覆盖。下载后核对同目录 `SHA256.txt`（两个文件都在里面）再双击运行。重复打开会把已有窗口提到前台。`-dotnet` 版底栏的版本号后面标着“内置 .NET”。

窗口内容：

| 位置 | 内容 |
|------|------|
| 顶栏左侧 | 总体状态（已连接 / 部分断开 / 已断开 / 连接中 / 等待日志）和行情延迟；知道行情源时标成“dxFeed 延迟”或“Rithmic 延迟” |
| 顶栏右侧 | 延迟来源（实时 / 日志）和本次会话的登陆时长 |
| 左侧列表 | Market Data、Repository、Trading System、PnL 四个连接 |
| 右侧详情 | 选中连接的状态、失败原因、对端地址、配置域名；延迟的峰值、采样时间、近 5 分钟分布、本机时钟偏移、行情源 |
| 底栏 | 回退到日志时最前面写“读不到实时延迟：<原因>”，然后是后台错误计数、当前 rlog 文件、版本、延迟来源 |
| 详情“实时读不到的原因” | 底栏原因的完整说明和处理办法 |
| 顶栏右侧“节点测速”按钮 | 手动测一次 ATAS 节点、Rithmic 网关和 / 或 dxFeed 服务器，见下方“节点测速” |
| 详情“上次节点测速” | 上次推荐的 ATAS 节点、Rithmic 网关和 dxFeed 行情口，时间和原因 |

左侧四个连接是固定版面，不滚动；右侧详情内容多时用滚轮滚动，每秒刷新不会把位置弹回顶部。

键盘：`Ctrl+T` 打开节点测速；`↑` / `↓` 或 `1`–`4` 切换连接；`PgUp` / `PgDn` / `Home` / `End` 滚动详情；在详情里点一下后可以 `Ctrl+A` 全选、`Ctrl+C` 复制。

窗口大小、位置、是否最大化和选中的连接会在关窗时记住；上次的位置不在任何显示器上（例如拔掉了副屏）时只恢复大小。

延迟有两个来源：

1. **实时**：ATAS 在运行时，内置的 LiveProbe 只读附着 ATAS 进程，找到 `ConnectorLatencyAdapter`，之后每秒读一次行情延迟。数值 60 秒没变化视为停滞，不再当实时数使用
2. **日志**：ATAS 只在延迟异常或恢复时往 app 日志写一行。没有实时数时显示最近一条，并标出是多久之前的

**行情源**：ATAS 写延迟日志时带着连接器名，例如 `Latency manager: dxFeed prop Data market data latency: median 1394 ms, peak 1394 ms`。程序从最近一条延迟记录里取出这个名字，在延迟旁标“dxFeed 延迟” / “Rithmic 延迟”，详情“行情源”写全名；还没有带名字的记录时显示“未知”。实时探针读的是 ATAS 当前行情连接的延迟，本身不带连接器名，所以行情源只来自 app 日志（ATAS 只在延迟异常或恢复时写这一行）。最近的延迟记录来自 dxFeed 时，Rithmic rlog 里 Market Data 的断开不再拦住实时读数。

行情延迟的含义大致是「本机收到时间 − 服务器时间戳」，所以本机时钟偏多少，读数就偏多少。详情页显示的「本机时钟偏移」用来判断这一点。

## dxFeed 实时延迟怎么读

对照的是本机 `C:\Program Files (x86)\ATAS X` 这一套安装里的行情管线，加上 2026-11-05 的平台日志。没有在线上抓 dxFeed 的包，也没有改 ATAS。RithmPulse 本身也不订阅 dxFeed：实时数来自 LiveProbe 只读 ATAS 内存，日志数来自 app 日志。

ATAS 打出来的那一行：

```text
Latency manager: dxFeed prop Data market data latency: median 1394 ms, peak 1394 ms
Latency manager: dxFeed prop Data market data latency back to normal: median 684 ms, peak was 2129 ms
```

`dxFeed prop Data` 是 TheTradingPit dxFeed 行情端的日志名。数字是下面这套算法的中位数，单位毫秒。本程序从最近一条这样的行里取出连接器名，标成“dxFeed 延迟”。

### 单笔延迟

时钟完成对时之后，每一笔合格事件：

```text
delay = UtcNow + TimeDifference - eventUtc - FeedDelay
```

- `UtcNow` 是处理这条事件时的机器 UTC。队列里排队的时间算在延迟里。
- `TimeDifference` 是对时偏移，加在本机 UTC 上。本机 NTP 端点是 `sntp.atas.net:123`。对时还没完成时，这一笔不进统计。
- `eventUtc` 是交易所事件时间，转成 UTC。
- `FeedDelay` 是数据源自带的固定延迟。实时源是 0。`Delayed15M` 是 15 分钟，先减掉，避免中位数停在 15 分钟附近。
- `delay < 0` 的样本不进中位数。这种样本最多每 60 秒打一行 `time / event / diff / delay`。

### 哪一种 dxFeed 事件

进中位数的是成交，盘口时间也进同一个计数器。

成交路径：

1. `TimeAndSale.Time`，Unix 毫秒。
2. `FromUnixTimestampMs` 转成时间。
3. 交易所若标了把成交时间当本地时间，再 `ToUtcTime`。
4. 调用行情连接器的 `ProcessTick`，再进 `ConnectorLatencyManager.ProcessTrade`。
5. 事件时间比上一笔还旧，则丢掉。

盘口路径走到 `ProcessMarketDepths`，时间换算相同，最后进同一个统计器。离现在 5 秒以内的盘口直接采样；更旧的盘口同样要求时间不倒退。

买卖报价的 `BidTime` / `AskTime` 只记下「最后收到行情」的本机 UTC，用来算数据断更（界面上的 DU）。报价不进这个中位数。

订单来回时间是另一个计数器，用本机 `DateTime.Now` 减订单时间。日志里的 market data latency 不是订单延迟。

K 线时间不进这个中位数。历史回补若没走 `ProcessTick`，也不进。TheTradingPit dxFeed 对 ES、NQ、GC 打过 `Recovery not supported`，当时的中位数来自实时成交和盘口。

### 中位数怎么来

统计器按 `(10 秒, 10 个样本)` 创建，并打开清除旧样本。

- 样本长度 10 秒。桶的起点按 UTC 对齐到 10 秒边界。
- 样本数 10。队列里最多留 10 个桶。
- 采样周期 = 10 秒 / 10 = 1 秒。这个周期用来驱动清理计时器。
- 同一只桶里的多笔延迟做整数平均：`sum(delayMs) / count`。
- 桶上同时留着累计和、笔数、这个整数平均。
- 对外的 `Median` 由这些桶的值调用 `CalcMedian` 得到，再 `TimeSpan.FromMilliseconds`。日志里的毫秒和单笔延迟是同一量级，取的是每桶平均值，不是累计和。
- 偶数个桶时中位数的取法在 `CalcMedian` 里。对照探针可以先排序取中间，再用下面的日志行对齐一次。

所以界面和日志上的一个数，是最近最多 10 个桶的中位数。桶宽 10 秒，整段大约 100 秒。它比「最近一笔成交的延迟」稳，也会慢半拍。

### 日志和界面各看哪条线

日志阈值是统计器里的固定 1 秒，和设置里的 500 / 2000 毫秒不是同一条线。

- 中位数 ≥ 1000 ms：写 WARN，带上当前中位数，以及这次告警期间中位数到过的最大值。持续偏高时每 10 秒再写一次。
- 中位数掉回 1000 ms 以下：写一行 back to normal，然后峰值清零。
- 2026-11-05 01:00:06 的 1394 ms 因此出现；6 秒后中位数 684 ms，告警结束。峰值 2129 ms 是这段里中位数本身到过的高点。

界面在「常规设置 → 数据延迟」。

- 警告数据延迟 500 ms，关键数据延迟 2000 ms。
- 0 到 500 ms 为良好，500 到 2000 ms 为警告，2000 ms 及以上为关键。
- 显示级别是「关键的」时，只有关键档才画在连接状态上。1394 ms 处于警告档，所以图上不亮，日志里已经有数。
- 显示级别改成「警告」后，中位数达到 500 ms 就显示「市场数据延迟 (MD)」。通知级别是「无」时不弹窗。

### 和本程序的关系 · 对照探针建议

**RithmPulse 的 LiveProbe** 只读附着 ATAS 进程，找到 `ConnectorLatencyAdapter`，每秒读一次界面用的那套延迟数。它不独立订阅 dxFeed，也不自己算桶中位数；读到的就是 ATAS 已经算好的值。行情源名字来自 app 日志里的 `Latency manager: …` 行，不是探针自己认的。

若要做**对照 / 研究用的独立订阅**（不是本程序的做法），建议在回调入口立刻取本机 UTC，不要等业务处理完再取时间：

```text
feedDelay = 实时账户 ? 0 : 15 分钟
on TimeAndSale:
    eventUtc = Unix 毫秒转 UTC
    若该交易所要求再转 UTC，先转
    若 eventUtc 早于上一笔合格时间，丢掉
    若对时未完成，丢掉
    delay = UtcNow + ntpOffset - eventUtc - feedDelay
    若 delay < 0，只记调试，不进桶
    否则按 eventUtc 落入的 10 秒桶累加

每秒看一次队列，丢掉超过 10 个的旧桶
publishedMs = 各桶 (sum / count) 的中位数
```

对照探针同时打两列，方便和 ATAS（以及本程序读到的数）对齐：

| 列 | 含义 |
|------|------|
| 最后一笔 | 当前 `delay` |
| ATAS 中位数 | 上面的桶中位数 |
| 10 秒逐笔中位数 | 最近 10 秒每笔延迟的中位数，用来看桶平均把尖峰抹平了多少 |

对时用同一台机器上的 NTP。偏移要用「真实 UTC 减本机 UTC」，和 ATAS 一样加到 `UtcNow` 上。

实时账户不要减 15 分钟。15 分钟延迟行情必须减，否则数字会停在 90 万毫秒附近。

盘口事件若带交易所时间，和成交加进同一组桶。报价时间不要加进去。

### 和 ATAS 对不齐时

先看这几项：

1. 对时是否已完成。未完成时 ATAS 的中位数是空的。
2. 是否把负延迟算进去了。ATAS 不算。
3. 是否把报价时间算进去了。ATAS 不算。
4. 对照探针若只订成交，盘口安静、成交也稀时，会和 ATAS 差一截。
5. 差整小时：交易所的 `ConvertTradeTimeToLocal` 为真，ATAS 多做了一次 `ToUtcTime`。
6. 对照探针在套接字读到的瞬间打点，ATAS 在连接器处理函数里打点。ATAS 的数包含它自己的排队；本程序读的就是这份带排队的数。
7. 日志安静只说明中位数低于 1 秒。中位数仍在算。

### 代码位置

都在 ATAS 安装目录里，只读即可。

| 程序集 | 类型 | 作用 |
|------|------|------|
| `OFT.DxFeed.dll` | `DxFeedConnector` | 成交、报价、盘口进入连接器 |
| `ATAS.DataFeedsCore.dll` | `ConnectorLatencyManager` | 单笔公式、1 秒日志线、10 秒重复告警 |
| `ATAS.DataFeedsCore.dll` | `MarketDataDelayPeriods` | `Realtime = 0`，`Delayed15M = 1` |
| `Utils.Common.dll` | `TimeStatisticsCounter` | 10 秒 × 10 桶，`CalcMedian` |
| `OFT.Platform.Core.dll` | `ConnectorLatencyAdapter` | 500 / 2000 毫秒和显示级别；本程序 LiveProbe 读的就是它 |

## 节点测速

点顶栏右侧的“节点测速”（或按 `Ctrl+T`）打开测速窗口。窗口顶部选测什么：

- **ATAS 节点**：逐个测 ATAS 的 Rithmic 节点（F2 / E2 / R2 / T2），推荐评分最低的一个
- **Rithmic 网关**：测 Rithmic Paper Trading 全部 15 个网关的所有服务器地址，推荐最快的网关（见下方“Rithmic 网关”）
- **dxFeed**：测 dxFeed 的 dxLink、TTP 行情口和合约表、登录服务器，推荐最快的行情口（见下方“dxFeed 服务器”）
- **全部**（默认）：依次测 ATAS 节点、Rithmic 网关、dxFeed 服务器。各段串行，不会互相干扰

只在按下时测一次，不会在后台持续测；测速在后台线程里跑，主窗口照常刷新；关掉测速窗口或主窗口会立即取消。测速窗口里 `F5` 重测，`Esc` 关闭。

**只读建议**：不会修改 ATAS 的任何设置。要换节点或网关，请在 ATAS 里自己选。

### ATAS 节点

每个节点：

1. 用 Windows 的 `IcmpSendEcho` ping 10 次（每次超时 1 秒）。普通用户权限就行，不需要管理员，也不调用 `ping.exe`
2. 连 TCP 6450 端口 3 次，每次超时 1500 ms，用单调时钟计时（只握手，不发数据）

表格列：节点、地址、平均 / 最小 / 最大 ping（ms）、丢包、TCP 6450 平均、评分、说明。按评分从低到高排序，推荐的那行高亮，下面写明推荐原因。

评分（与原来的 .bat 脚本一致，越低越好）：

```
评分 = 平均 ping + 丢包率(%) × 20 + TCP 平均 × 0.1
TCP 3 次都连不上：再加 10000
一次 ping 回复都没有：999999（不可用）
```

ICMP 被拦（公司网络、防火墙、某些代理会丢掉 ping）时脚本只会说“没有可用节点”，这里改为：

| 情况 | 怎么评分 |
|------|----------|
| 所有节点都收不到 ping 回复，或本机无法发 ICMP | 只按 TCP：`TCP 平均 + TCP 失败率(%) × 20`；窗口里说明“ICMP 收不到回复，只按 TCP 评分”，这时的分数不能和脚本的分数直接比较 |
| 部分节点回 ping、个别节点 ping 不通但 TCP 能连 | ping 不通的节点按 `5000 + TCP 平均` 排在能 ping 通的节点之后、TCP 连不上的节点之前，并点名说明 |
| ping 和 TCP 都不通 | 不可用 |

只要有节点回 ping，能 ping 通的节点分数就和脚本完全一样。

**代理 / TUN**：Clash、sing-box 等的 TUN 模式会接管 TCP，测到的是到本机代理的时间。出现下面任一情况时窗口提示“结果可能被代理/TUN 干扰”，并建议关掉 TUN 或把这些 IP 设为直连后再测：

- 节点解析到 `198.18.0.0/15`（fake-ip 网段）
- 连公网服务器的 TCP 握手不到 2 ms
- ping 至少 10 ms，而 TCP 平均还不到最小 ping 的一半

**节点列表内置在程序里**：F2 `51.178.130.10`、E2 `142.132.201.231`、R2 `65.21.32.251`、T2 `135.181.115.236`，TCP 端口 6450。

### Rithmic 网关

地址来自 Rithmic Paper Trading 的 15 个网关的 connection_params 文件（Cape Town、Chicago Area Summary、Colo 75、Colo 75 Summary、Europe、Frankfurt、Hong Kong、Mumbai、NYC Area、Sao Paolo、Satellite Link、Seoul、Singapore、Sydney、Tokyo），每个网关的全部 `MML_*_ADDR`：网关服务器（`MML_LOC_BROK_ADDR`）、域名服务器、许可服务器、日志服务器。去重后约 77 个 host:port、44 个域名。

1. **DNS**：每个域名只解析一次，显示解析到的 IP；解析失败的标“DNS 解析失败”，不再连
2. **TCP**：每个 host:port 只测一次（多个网关共用的地址结果共用），连 3 次，每次超时 1500 ms
3. **ICMP**（可选，勾“Rithmic 也 ping”）：每个解析出的 IP ping 4 次，只显示，不参与评分。fake-ip 地址不 ping
4. **并发有上限**：最多 12 个地址同时测，不会一下子打出几百个连接；关窗随时取消

结果和 ATAS 节点画在同一张表里（相同列、字体、行高和颜色）：网关名、网关服务器地址、ping（勾了“Rithmic 也 ping”才有）、丢包 / TCP 失败率、TCP、评分；说明列写可达 n/m、最快 TCP、推荐或代理提示。勾“显示每个地址”在网关下展开每个地址的角色、IP、TCP / ping 和问题。

```
网关评分 = 网关服务器的 TCP 平均 + TCP 失败率(%) × 20     越低越好
网关服务器 3 次都连不上（或 DNS 失败）：不推荐
```

只用网关服务器评分，是因为域名 / 许可 / 日志服务器是各网关共用的同一批芝加哥服务器，拿它们算平均或中位数会把所有网关拉成差不多；它们的可达数和中位数只作参考。

代理 / TUN 同样会提示：Rithmic 域名解析到 `198.18.0.0/15`（Clash / sing-box 的 fake-ip）时，单独说明有几个域名是 fake-ip，建议关掉 TUN / fake-ip，或把 `*.rithmic.com`、`*.rithmic.net`、`*.theomne.com`、`*.theomne.net` 设为直连后再测；连公网 IP 的 TCP 握手不到 2 ms 也会标出。

只含公开的服务器地址和端口：生成脚本不读用户名（参数文件里只有 `USER=my_user_name` 占位）、证书路径等内容，域名只接受上面四个后缀或 IPv4。

**更新网关地址**：Rithmic 发新的参数文件时，把 `* connection_params.txt` 放进 `tools/rithmic_params/`（替换旧的），然后运行

```bat
python tools\gen_rithmic_nodes.py
```

重新生成 `src/rithmic_nodes.py`（这个文件不要手改），再构建即可。`python tools\gen_rithmic_nodes.py --check` 只检查它是否最新，测试里也会检查。

### dxFeed 服务器

内置的 dxFeed 地址（编进程序，不读外部配置）：

| 名称 | 地址 | 测法 | 用途 |
|------|------|------|------|
| dxLink RT | `get-prod-dxlink-rt.dxfeed.com:443` | TCP + TLS | 行情口（dxLink WebSocket 实时行情） |
| TTP HTTPS | `trading-dxfeed.thetradingpit.com:443` | TCP + TLS | 行情口（The Trading Pit） |
| TTP FRA 6450 | `54.93.62.212:6450` | 只测 TCP | 行情口（TTP 法兰克福） |
| IPF | `get-prod-ipf.dxfeed.com:443` | TCP + TLS | 合约表，非行情，不参与推荐 |
| Auth | `authdxfeed.volumetricatrading.com:443` | TCP + TLS | 登录口，非行情，不参与推荐 |

- 每个域名解析一次 DNS；443 口做 3 次 TCP + TLS 握手（SNI 为域名，只计时握手，不校验证书、不发送任何数据、不订阅行情、不需要账号），6450 口连 TCP 3 次。有界并发，关窗随时取消
- TLS 时间从开始连接算起（相当于 curl 的 `time_appconnect`），超时：TCP 6 秒、TLS 共 8 秒、6450 TCP 3 秒
- 评分：443 口 `TLS 平均 + 失败% × 20`；TCP 能连但 TLS 握不成功为“不推荐”（`10000 + TCP 平均`）；完全连不上为“不可用”。6450 口 `TCP 平均 + 失败% × 20`。推荐评分最低的行情口
- 代理 / TUN：域名解析到 198.18.0.0/15（fake-ip）、TCP 握手 < 2 ms，或 TCP 不到 TLS 的十分之一时提示“结果可能被代理/TUN 干扰”。TLS 要和真实服务器握手，经代理时仍可比较；只测 TCP 的 6450 口被代理接住时测到的只是本机代理，不参与推荐。要测直连，可把 `*.dxfeed.com`、`*.thetradingpit.com`、`*.volumetricaprop.com`、`*.volumetricatrading.com` 设为直连后再测
- 443 口按 TLS（约 2 个往返）评分、6450 口按 TCP（1 个往返）评分，两者同时可用时原因里会写明口径不同

### 内置、上次结果

ATAS 节点、Rithmic 网关和 dxFeed 服务器列表都编进程序里，仍然是单文件 exe，不需要 PyInstaller 附加数据，也不读任何外部节点配置文件（`nodes.json` 之类即使存在也忽略）。

结果保存在 `%LOCALAPPDATA%\RithmPulse\nodetest.json`，主窗口详情的“上次节点测速”显示推荐的 ATAS 节点、Rithmic 网关和 dxFeed 行情口，时间和原因；只测了其中一部分时，其余保留上次的结果。

## 读写的文件

只读：

- `%APPDATA%\ATAS X\Connectors\Rithmic\rlogs_*.NNN`：连接状态
- `%APPDATA%\ATAS X\Logs\app_YYYYMMDD.log`：服务器区域和日志延迟

写入（都在临时目录或本地应用目录，可随时删除）：

| 文件 | 用途 |
|------|------|
| `%LOCALAPPDATA%\RithmPulse\hooks\LiveProbe.exe` | 普通版的探针，从 exe 内释放；内容没变不重写，正在运行时不替换 |
| `%LOCALAPPDATA%\RithmPulse\hooks\dotnet\LiveProbe.exe` | `-dotnet` 版的探针（自带运行时） |
| `%LOCALAPPDATA%\RithmPulse\window.json` | 窗口大小、位置、选中的连接 |
| `%LOCALAPPDATA%\RithmPulse\nodetest.json` | 上次节点测速的结果 |
| `%TEMP%\ATASX-rithmic-live.txt` | 探针写出的实时延迟 |
| `%TEMP%\ATASX-rithmic-slot.txt` | 探针缓存的对象地址 |
| `%TEMP%\ATASX-liveprobe.log` | 探针日志，1MB 轮转 |
| `%TEMP%\RithmPulse.log` | 窗口的诊断日志，1MB 轮转 |
| `%TEMP%\RithmPulse.err` | 窗口启动失败时的错误详情 |

## 常见情况

底栏统一写成“读不到实时延迟：<原因>”，一次只显示最要紧的一条；完整说明在详情的“实时读不到的原因”，以及 `%TEMP%\ATASX-liveprobe.log`。

| 底栏原因 | 处理 |
|------|------|
| ATAS 未运行（找不到 OFT.PlatformX.exe 进程） | 打开 ATAS；只显示日志值 |
| 缺少 .NET 8 运行时 x64 → 请安装，或改用 RithmPulse-<版本>-dotnet.exe | 安装 .NET 8 运行时 x64，或换 `-dotnet` 版 |
| 内置 .NET 启动失败（退出码 0x80008096），请重新下载 | `-dotnet` 版的文件不完整，重新下载并核对 SHA256 |
| 权限不足（ATAS 以管理员身份运行）→ 请以管理员身份运行 RithmPulse | 右键“以管理员身份运行”本工具，或让 ATAS 以普通权限运行 |
| 探针文件缺失或无法写入 / 探针无法启动 / 探针启动后立即退出（退出码 …）/ 探针没有响应（可能被杀毒软件拦截） | 把 `%LOCALAPPDATA%\RithmPulse\hooks` 加入杀毒软件白名单后重开 |
| ATAS 版本不兼容（内存里找不到延迟对象的类型） | 这个版本的 ATAS 改了内部结构，请反馈 ATAS 版本号和 `%TEMP%\ATASX-liveprobe.log` |
| 正在扫描 ATAS 内存（已 N 秒） | 第一次查找延迟对象，通常几秒到一分钟 |
| 内存里还没找到延迟对象，稍后重新扫描 | 刚登陆或行情还没订阅，探针会自动重试 |
| 行情未连接（内存读数为 0） | ATAS 的行情（Rithmic / dxFeed）没连上 |
| 内存读数 1 分钟没变化（数值停滞），正在重新查找 | 连接可能已断或对象已失效；期间用日志值 |
| Rithmic 行情连接已断开，不采用内存读数 | Market Data 断开时不显示实时数 |
| 探针出错（…） | 括号里是探针日志最后一行；持续出现请反馈日志 |
| 正在启动探针 / 正在连接探针 | 刚打开时的过渡状态 |

## 从源码运行

```bat
python src\watch.py
python src\watch.py --check <rlog 路径> [app 日志路径]
python src\watch.py --version
```

只用 Python 标准库（3.12 测试过）。从源码运行时实时延迟需要先构建探针到 `hooks\LiveProbe.exe`（按普通版运行）。

## 构建

需要 Python 3.12、.NET 8 SDK：

```bat
python -m pip install -r requirements-build.txt
build.bat            :: 普通版
build.bat dotnet     :: 自带 .NET 的版本
```

普通版产物在 `dist\RithmPulse.exe`（探针框架依赖，输出到 `hooks\`），并归档到 `releases\<版本>\RithmPulse-<版本>.exe`（同版本号内容不同会拒绝覆盖）。`dotnet` 版产物在 `dist\RithmPulse-dotnet.exe`（探针以 win-x64 自包含单文件发布、压缩，输出到 `hooks-dotnet\`），不归档。

## 测试

```bat
python -m pytest -q tests
```

在 Linux / macOS 上测试会自动换上 Win32 垫片；界面测试需要 tkinter 和显示器（可用 `xvfb-run`）。

## 发版

1. 改 `VERSION.txt`（唯一版本号来源）
2. 在 `CHANGELOG.md` 写这一版的变化
3. 提交后打标签 `v<主>.<次>.<修>` 并推送；GitHub Actions 会在 Windows 上跑测试、构建普通版和 `-dotnet` 版两个单文件 exe、检查探针是否自包含、计算 SHA256，并上传到同名 Release

## 目录

| 路径 | 说明 |
|------|------|
| `src/` | 窗口（`watch`）、采集（`collector`、`logtail`）、解析（`parse`）、探针管理（`live_attach`）、Win32（`winproc`、`winicon`）、诊断（`diag`）、读不到实时延迟的原因（`reasons`）、版本与发行包（`version`）、时钟（`sntp`）、界面状态与滚轮（`uistate`）、节点测速（`nodetest` 测量与评分、`rithmictest` Rithmic 网关测速、`rithmic_nodes` 内置网关地址（生成）、`dxfeedtest` dxFeed 服务器测速、`dxfeed_nodes` 内置 dxFeed 地址、`nodewin` 测速窗口） |
| `probe/LiveProbe/` | .NET 8 只读探针（ClrMD） |
| `tests/` | pytest |
| `tools/gen_version_info.py` | 由 `VERSION.txt` 生成 exe 版本资源 |
| `tools/gen_rithmic_nodes.py`、`tools/rithmic_params/` | 由 Rithmic 参数文件生成 `src/rithmic_nodes.py` |
| `.github/workflows/release.yml` | 发布流程 |

## 约束

- 只读：任何改动都不能改变 ATAS 的连接或行为
- 不能拖慢 ATAS：探针低优先级，扫描限速，稳态每秒一次小读
- 单个源文件不超过 500 行
