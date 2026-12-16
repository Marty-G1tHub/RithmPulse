# RithmPulse

一个只读的小窗口，盯着 ATAS 里行情连接（Rithmic / dxFeed）的状态和行情延迟。

- **只读**：不改连接设置，不启动、不重启 ATAS，不注入代码
- **不拖慢 ATAS**：探针优先级低于 ATAS，平时每秒只读一个数
- **单文件**：`RithmPulse-<版本>.exe`，双击即用
- **纸墨界面**：主窗口与测速窗口同一套纸墨配色与排版，控件等高、细线分隔、无圆角阴影；状态色只表示连接状态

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
| 顶栏左侧 | 总体状态（已连接 / dxFeed 已连接 / 部分断开 / 已断开 / 连接中 / 等待日志）和行情延迟；知道行情源时标成“dxFeed 延迟”或“Rithmic 延迟” |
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

1. **实时**：ATAS 在运行时，内置的 LiveProbe 只读附着 ATAS 进程，找到 `ConnectorLatencyAdapter`，之后每秒读一次行情延迟。数值 60 秒没变化视为停滞，不再当实时数使用。ATAS 退出重开或行情源断线重连后会自动重新查找新的延迟对象（约数秒到十余秒），查找期间顶栏回退日志并显示“正在扫描”
2. **日志**：ATAS 只在延迟异常或恢复时往 app 日志写一行。没有实时数时显示最近一条，并标出是多久之前的

**行情源**：延迟旁标“dxFeed 延迟” / “Rithmic 延迟”，详情“行情源”写连接器全名。优先用 LiveProbe 从 ATAS 内存认出的连接器名；认不出时回退到 app 日志 `Latency manager: …` 行（ATAS 只在延迟异常或恢复时写）。还没有带名字的记录时显示“未知”。最近的延迟来自 dxFeed 时，Rithmic rlog 里 Market Data 的断开不再拦住实时读数。

行情延迟的含义大致是「本机收到时间 − 服务器时间戳」，所以本机时钟偏多少，读数就偏多少。详情页显示的「本机时钟偏移」用来判断这一点。

## dxFeed 行情延迟

用 ATAS 的 dxFeed 连接时，本程序和 Rithmic 一样只读、不订阅：

- **实时**：LiveProbe 附着 ATAS，读 `ConnectorLatencyAdapter`（界面同一套数）。能认出连接器名时标成“dxFeed 延迟”，并尽量带上最后一笔 / 峰值（读不到就空着，不猜）
- **双源**：dxFeed 和 Rithmic 同时连着时两路都显示（如“dxFeed 108 ms · Rithmic 571 ms”）；行情源名只认含 dxFeed / Rithmic / TheTradingPit / prop Data 的连接器名，认不出的标“未知”
- **日志**：ATAS 只在延迟异常或恢复时写 `Latency manager: dxFeed … market data latency`；没有实时数时显示最近一条，详情“行情源”写连接器全名
- **服务器测速**：节点测速里的“dxFeed”模式测的是到行情口的 TCP/TLS 握手时间，不是订阅延迟，见下方

## 节点测速

点顶栏右侧的“节点测速”（或按 `Ctrl+T`）打开测速窗口。窗口顶部选测什么：

- **ATAS 节点**：逐个测 ATAS 的 Rithmic 节点（F2 / E2 / R2 / T2），推荐评分最低的一个
- **Rithmic 网关**：默认只测 15 个网关服务器（快速模式）；勾选“测全部地址”才测每个网关的全部服务器地址，推荐最快的网关（见下方“Rithmic 网关”）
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
网关评分 = 网关服务器的 TCP 中位数 + TCP 失败率(%) × 20     越低越好
网关服务器 3 次都连不上（或 DNS 失败）：不推荐
```

默认快速模式只测 15 个网关服务器（约数秒）；勾选“测全部地址”才测去重后的全部端点。评分用中位数抗冷启动尖峰，说明列展示抖动。只用网关服务器评分，是因为域名 / 许可 / 日志服务器是各网关共用的同一批芝加哥服务器，拿它们算平均或中位数会把所有网关拉成差不多；它们的可达数和中位数只作参考。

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
- 评分：443 口 `TLS 中位数 + 失败% × 20`；TCP 能连但 TLS 握不成功为“不推荐”（`10000 + TCP 中位数`）；完全连不上为“不可用”。6450 口 `TCP 中位数 + 失败% × 20`。说明列展示抖动。推荐评分最低的行情口
- 当 443（TLS，约 2 个往返）与 6450（TCP，1 个往返）同时直连可用时，推荐排名按 **1-RTT TCP 中位数 + 失败惩罚** 同口径比较，避免 2-RTT 裸比 1-RTT；原因里会写明已按同口径比较
- 代理 / TUN：域名解析到 198.18.0.0/15（fake-ip）、TCP 握手 < 2 ms，或 TCP 不到 TLS 的十分之一时提示“结果可能被代理/TUN 干扰”。TLS 要和真实服务器握手，经代理时仍可比较；只测 TCP 的 6450 口被代理接住时测到的只是本机代理，不参与推荐。要测直连，可把 `*.dxfeed.com`、`*.thetradingpit.com`、`*.volumetricaprop.com`、`*.volumetricatrading.com` 设为直连后再测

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
| `.github/workflows/ci.yml`、`release.yml` | PR/推送上的测试与探针自检；打 `v*` 标签后的发版 |

## 约束

- 只读：任何改动都不能改变 ATAS 的连接或行为
- 不能拖慢 ATAS：探针低优先级，扫描限速，稳态每秒一次小读
- 单个源文件不超过 500 行

## 开发者与 Agent 接手

新接手请先读仓库根目录的 `AGENTS.md`；LiveProbe 机制、关键技术决策和待验证项见 `docs/HANDOFF.md`。
