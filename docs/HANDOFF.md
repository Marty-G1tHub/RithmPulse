# RithmPulse 研究与实现交接

给需要改延迟探测、测速或发版流程的开发者 / Agent。用户怎么用产品，以 `README.md` 为准；版本记事以 `CHANGELOG.md` 为准。本文件只补仓库里原先散落在源码注释、测试和提交说明中的机制与决策，便于不必从零反推。

文中的类型名、方法名、阈值和文件名均对照当前 1.0.11.0 源码。若源码已变，以源码为准。

## 总体架构

```
ATAS (OFT.PlatformX.exe)
  └─ 托管堆中的 ConnectorLatencyAdapter（行情 / 订单延迟 + 可实时读取的 Last/Peak LiveField）

LiveProbe.exe  （.NET 8，ClrMD 只读附着，低优先级）
  └─ 无 BOM UTF-8 原子写入 %TEMP%\ATASX-rithmic-live.txt
       （可选缓存 %TEMP%\ATASX-rithmic-slot.txt；日志 ATASX-liveprobe.log）

Python 主程序（watch.py + collector.py）
  ├─ 读 live 文件（实时，按源分桶 5 分钟统计）
  ├─ 读 %APPDATA%\ATAS X\Connectors\Rithmic\rlogs_*（四个连接状态）
  ├─ 读 %APPDATA%\ATAS X\Logs\app_YYYYMMDD.log（日志延迟与连接器名）
  └─ ProbeSupervisor 部署并拉起探针（--parent <监视器 PID>）
```

主程序是 Python 3.12 标准库 + tkinter，打包用 PyInstaller 单文件。LiveProbe 用 `Microsoft.Diagnostics.Runtime` 3.1.512801，项目文件是 `probe/LiveProbe/LiveProbe.csproj`（`WinExe`，`net8.0-windows`，版本号从仓库根目录 `VERSION.txt` 读取）。

进程目标固定为 `OFT.PlatformX` / `OFT.PlatformX.exe`。延迟对象类型固定为 `OFT.Platform.Managers.Connections.ConnectorLatencyAdapter`，在模块名含 `OFT.Platform.Core` 的程序集里查找（`Finder.TryShape`）。

## 兼容运行时名称（不得改）

这些字符串是 Python 端与探针、以及已安装旧构建之间的约定，`tests/test_misc.py` 会断言：

| 用途 | 名称 |
|------|------|
| 窗口单实例互斥体 | `Local\ATASXRithmicWatch`（`src/watch.py` 的 `MUTEX_NAME`） |
| 探针单实例互斥体 | `Local\RithmicWatchLiveProbe`（`live_attach.PROBE_MUTEX` 与 `Program.MutexName`） |
| 实时延迟文件 | `%TEMP%\ATASX-rithmic-live.txt` |
| 对象地址缓存 | `%TEMP%\ATASX-rithmic-slot.txt` |
| 探针日志 | `%TEMP%\ATASX-liveprobe.log` |

窗口侧诊断日志已用新名：`%TEMP%\RithmPulse.log`、`RithmPulse.err`。探针释放目录是 `%LOCALAPPDATA%\RithmPulse\hooks\`（普通版）和 `hooks\dotnet\`（`-dotnet` 版）。重复打开时把已有窗口提到前台。

不要在 `README.md` 里增加「与旧版」关系章节；用户文档只描述当前产品行为。

## LiveProbe 工作机制

核心文件：

| 文件 | 职责 |
|------|------|
| `Program.cs` | 入口、守护循环、1Hz 采样（含 `LiveField`）、无 BOM UTF-8 写 live / 缓存、静默与扫描心跳 |
| `Finder.cs` | ClrMD 查找适配器、认连接器名、定位 `LiveField`（Last/Peak 字段描述符）、堆扫描回退 |
| `SlotCache.cs` | slot 缓存 v6 编解码、相对/绝对描述符、窄扫后相对重挂；`--selftest` |
| `FeedName.cs` | 连接器名白名单、种类归类、last/peak 合理性；`--selftest` |
| `Rescan.cs` | 重发现策略、退避曲线、`PruneTracker` 保龄、整表替换、`IncompatibleGraceMs`；`--selftest` |
| `ProbeLog.cs` | 探针日志，超过 1MB 轮转一份 |

要点：

- 只读附着：`DataTarget.AttachToProcess(pid, suspend: false)`。诊断会话只用来拿方法表、字段偏移、适配器地址和名字，随即释放。之后用 `ReadProcessMemory` 按缓存地址重读。
- 适配器是小对象，只在 Gen0–Gen2 找。大对象堆里同样的方法表数值视为误匹配。
- `LatencyValue<T>` 是 struct：字段偏移从对象指针后面的方法表算起，按 double 读内部值（0.2.2 起；按名字识别行情 / 订单字段是 1.0 的 G13，只接受 double）。
- 找到后把地址写入 slot 缓存。缓存格式当前为 **v6**（1.0.11：持久化 Last/Peak 的 `LiveField` 描述符，不是冻结数值；`@offset:kind` 表示字段在 adapter 自身，窄扫换地址后可相对重挂；`obj:mt:offset:kind` 表示挂在子对象上）。旧 v5 及更早整文件丢弃（v5 末列可能是冻结 last/peak 数值，绝不能当偏移读）。不匹配当前 PID / 启动时间的缓存同样丢弃。
- 若缓存里已经有连接器名，或 Last/Peak 挂在子对象上，不再走窄范围扫堆，直接完整查找。窄扫仅在无名字且描述符都在 adapter 自身时可走，并在换地址后按相对偏移重挂 LiveField。
- 探针进程优先级为 `BelowNormal`。堆扫描约按 60MB/s 限速（`Finder` 里 `MsPerMb = 15`），读不了的内存按 4KB 页跳过。
- 完整查找可能要数秒：`LiveBeat.Scanning()` 在查找期间每秒写 `scanning` 状态行，避免监视器因 `LIVE_ALIVE_SEC`（8 秒）把探针判死。
- `--parent PID`：监视器退出则探针退出。`--pid`：指定 ATAS 进程退出则探针退出。`--once`：采一次样，找不到进程返回 2。`--selftest`：纯逻辑自检，不碰进程内存。
- live 文件先写临时文件再改名。1.0–1.0.7 为 6 列；1.0.8 末尾追加 `feed` / `last` / `peak`（读不到留空）；1.0.9 起一个行情源一行，**主读数在最后一行**（旧监视器只读最后一行仍能工作），同一次写入 `seq` 相同。解析端：不少于 6 列且前 6 列合法即认。

主读数选择（`Program.Better`）：一分钟内变过的优先；都新鲜时有名字优先于没名字，dxFeed 优先于其他，再比谁最近变过、谁较大。

`last` / `peak`（1.0.11）：`Finder` 记录 `LiveField(Obj, Mt, Offset, Kind)`，每秒 `ReadLiveField` 先校验方法表再 `ReadProcessMemory`；已移除扫描期静态 Median 回填与冻结快照。字段名仍须同时带 last|peak 与 latency|delay（数值或 TimeSpan）；`≤1 ms` 或比行情延迟小一个数量级的 last 丢掉。不独立订阅行情，不另订 NTP，沿用 ATAS 已对时后的数。行情延迟大致是「本机收到时间 − 服务器时间戳」，本机时钟偏移会直接反映在读数上。

状态行包括：`ok`、`stale`、`zero`、`scanning`、`no_atas`、`access_denied`、`not_found`、`error`、`incompatible`。`incompatible` 表示进程没有 CLR、找不到 `ConnectorLatencyAdapter`、或延迟字段认不出；1.0.11 起过 15 秒启动宽限期后锁定并不再循环扫堆。

## 连接器名识别（v1.0.9）

`Finder.DiscoverFeeds` 用 ClrMD 枚举全部方法表匹配的 adapter。`Finder.NameFrom` 从 adapter 出发广度优先走引用（最多 3 跳、300 个对象），优先排队类型名或字段名像 Connector / DxFeed / Rithmic 的引用。字段里的字符串必须通过 `FeedName.LooksLikeFeed` 才收下；托管类型名里的 DxFeed / Rithmic 作旁证，与字符串冲突时信类型名。

白名单关键词（大小写不敏感）：`dxfeed`、`rithmic`、`thetradingpit`、`prop data`。拒绝：长度小于 4 或大于 120、含 `latency`、URL / 路径、无空格却带点的主机名或类型名、`OFT.` / `ATAS.` / `System.` 前缀、控制字符。因此 `AX`、`OFT.DxFeed.DxFeedConnector`、`get-prod-dxlink-rt.dxfeed.com` 等不会被当成连接器名。

Python 端 `parse.looks_like_feed` / `parse.feed_kind` 使用同一套规则。TheTradingPit 与 prop Data 归类为 dxFeed。

每个 adapter 会在探针日志里写一行：地址、名字或 `unnamed`、依据、last/peak 是否定位到 LiveField。

## 监视器侧（Python）

- `live_attach.ProbeSupervisor`：按 SHA256 决定是否部署探针；先写临时文件再 `os.replace`；探针正在运行时不替换。启动参数为 `--parent <本进程 PID>`，`CREATE_NO_WINDOW`。很快退出则 3 秒到 5 分钟指数退避。缺 .NET 运行时的退出码按 `0x80008096` 识别。1.0.11：`ensure_running()` 在自有探针进程仍存活时不再做全系统进程快照。
- `watch.reader`（1.0.10）：**不论当前是否在用实时读数**，都每 3 秒调用 `ensure_running`。旧逻辑只在「不是 live」时拉起，ATAS 重开后若旧 live 文件仍在 8 秒活窗内，探针可能已经退出却不会被重启。纯 dxFeed 会话顶栏显示「dxFeed 已连接」并独立计会话时长。
- `collector.LiveWatcher`：以 live 文件的 `seq` 是否在走判断探针是否活着（`LIVE_ALIVE_SEC = 8`），不看墙上时钟。只有 `state == ok` 且数值在 60 秒内变过才算可用。1.0.11：在 `Collector.poll()` 过滤 `rithmic_down` 后按源分桶记录 5 分钟历史。
- `collector.Collector._live_sources`：实时探针认出的名字优先，app 日志里的旧名字不会覆盖；只有单一来源且探针没认出名字时才借用日志名。Rithmic 行情（rlog 里 Market Data）断开时，只丢弃 Rithmic 和未识别源，dxFeed 源照常。
- scanning / not_found / stale / zero 等非 `ok` 状态不得继续采用上一秒的实时读数，此时回退日志。相关回归见 `tests/test_collector.py`。
- `winproc.focus_window`（1.0.11）：精确查找失败时 `EnumWindows` 匹配 `RithmPulse` / `RithmicWatch` 标题前缀。
- `sntp.py`（1.0.11）：优先 `sntp.atas.net`，过滤 RTT > 500 ms 样本。

## v1.0.7–v1.0.11 决策脉络

### 1.0.7：引入 dxFeed

节点测速增加 dxFeed 服务器（内置地址，测 TCP/TLS 握手，不是订阅延迟）。主窗口开始从 app 日志的 `Latency manager: <连接器> market data latency` 取出行情源名，延迟旁标「dxFeed 延迟」或「Rithmic 延迟」。最近的延迟来自 dxFeed 时，Rithmic rlog 的 Market Data 断开不再拦住实时读数。兼容名称不变。

### 1.0.8：在内存里读 dxFeed 延迟

LiveProbe 在扫描时尽量认出 adapter 对应的连接器名，live 行在兼容旧 6 列的前提下追加 `feed` / `last` / `peak`。仍只读 ATAS 内存，不独立订阅、不连生产行情口、不另订 NTP。缓存升为 v4。

曾经在 README 里写过一篇「dxFeed 实时延迟怎么读」的研究长文（提交 e9087cf），1.0.8 已撤回；用户文档只保留短说明「dxFeed 行情延迟」。机制结论以本文件和源码为准，不要把长文加回 README。

### 1.0.9：名字误认与双源只显示一个

问题：连接器名会误标成 `AX` 或其它垃圾名，dxFeed 旁不显示「dxFeed」；dxFeed 与 Rithmic 同时连接时两路延迟不能分开展示。

处理：

- 白名单见上。`--selftest` 在 CI 校验接受 / 拒绝用例。
- `Finder.Find` 优先用 ClrMD 列出的**全部** adapter 逐个校验（`FromAdapters`），不再扫到第一个正数就停。列不出时才回退 `Finder.Scan`（读到正数或两个对象就停，这是回退路径，不是双源的主路径）。
- live 文件一个行情源一行；主窗口形如「dxFeed 108 ms · Rithmic 571 ms」，详情有「各行情源」；认不出名字的标「未知」。
- 缓存升为 v5，作废 1.0.8 缓存里可能误认的名字。

### 1.0.10：重连后盯着旧对象

问题：ATAS 退出再打开，或 Rithmic / 行情源断线重连后，经常抓不到最新延迟。

根因（对照 `Rescan.cs` / `Program.Watch` 注释与实现）：

1. 同一 ATAS 进程里只要还有一路 `ConnectorLatencyAdapter` 能读，旧逻辑就不整表重扫；重连后新对象进不了 slot 表，一直盯着旧地址（数值冻结或 stale）。
2. ATAS 退出超过约 20 秒，探针会自杀；重开后要等监视器再拉起。
3. 完整 ClrMD 查找要数秒，其间若不写 live，监视器会把探针判死，并和旧读数竞态。

处理：

- `Rescan.NeedDiscover` 在以下情况触发完整查找（两次查找最短间隔 `MinGapMs = 3000`）：
  - slot 空、读失败、主读数 stale（`StaleMs = 60000`）、或行情源种类缺口：间隔 `EmptyRetryMs = 5000`
  - 种类缺口 = 曾认出的 dxFeed / Rithmic 现在缺席，或「至少一路新鲜、另一路停住超过 `SoftStaleMs = 15000`」（`KindGap` = `KindAbsent` 或 `KindStale`）
  - 两路都还新鲜时，`PeriodicMs = 120000` 保底重发现
  - 全员停住不按 15 秒软停滞猛扫，避免休市时打满 ATAS
- 有新结果就**整表替换**（`MergeSlots`）：旧孤儿地址不得留下冒充新值；新结果为空则保留旧表，避免抖空。读失败的 slot 用 `DropUnread` 当场丢掉（全部读失败则不动）。
- 整表重找后清空年龄跟踪，避免旧地址的 `ChangedAt` 立刻再次触发软停滞重查。
- ATAS 暂时退出时探针写 `no_atas` 并继续等待（仍受 `--parent` 约束），不再 20 秒无进程就退出。
- 查找期间写 `scanning` 心跳；监视器在 scanning / not_found 时不得继续显示上一秒的 ok 延迟。
- `--selftest` 覆盖换 PID、同进程换连接器、读失败再恢复、旧地址不得冒充。Python 测试覆盖 recovery、scanning 心跳、双源掉一路。

1.0.10 **没有**改 1.0.9 的双源显示与名字白名单，也没有改兼容互斥体、TEMP 文件名或旧单行 live 格式。

### 1.0.11：保真度、静默重发现与测速同口径

问题：休市或断线时旧对象每约 60 秒被 `tracker.Clear()` 洗白成 `ok`；有活源时完整重发现仍让前台闪回“正在扫描”；Last/Peak 是扫描瞬间冻结值；探针重启后缓存不带 LiveField，要等下次完整查找（健康样本下最长约 120 秒）才恢复；测速用平均值易被冷启动尖峰拉偏，dxFeed 443 TLS 与 6450 TCP 口径不同。

处理：

- **保龄与退避**：`Rediscover` 改用 `Rescan.PruneTracker` 只移除已消失地址，保留存活地址的 `ChangedAt`；连续未发现新对象时 `5s → 15s → 30s → 60s → 120s` 退避。
- **重连不失忆**：同 PID 内 `expectedKinds` 用 `UnionWith` 并集。
- **静默后台重发现**：仍有新鲜活源（`periodic` / 部分 `kind_gap`）时，`LiveBeat.KeepAlive` 每秒继续读当前 slot；`Dispose()` 在改 `slots`/`tracker` 前先 `Join` 心跳线程。
- **incompatible**：删除 `failed >= 3` 绕过；过 15 秒启动宽限期后锁定，不再空转扫堆。
- **LiveField + 缓存 v6**：见上文；`SlotCache.SelfTest` 覆盖相对/绝对编解码、旧裸数字拒绝、窄扫相对重挂。
- **监视器 / 测速**：按源分桶统计、纯 dxFeed「dxFeed 已连接」、Rithmic 默认只测 15 个 broker（勾选「测全部地址」全量）、评分改中位数并展示抖动；dxFeed 跨协议直连时按 1-RTT TCP 中位数 + 失败惩罚同口径排名。
- **工程**：`tests/feed_name_cases.json` 锁定 Python / C# 白名单一致；新增 `.github/workflows/ci.yml`（PR/推送跑 pytest + LiveProbe `--selftest`，不发版）。`release.yml` 行为不变。

1.0.11 **没有**改兼容互斥体、TEMP 文件名或旧单行 live 格式；live 仍可一个行情源一行、主读数在最后一行。

## 内嵌节点与测速

三类地址都编进程序，构成单文件 exe 的一部分，不需要 PyInstaller 附加数据，也不读外部配置：

- ATAS 节点（`nodetest.DEFAULT_NODES`）：F2 / E2 / R2 / T2，TCP 6450。评分规则见 README（与原先的节点测试脚本一致，并补充了 ICMP 被拦时的 TCP 回退和代理 / TUN 提示）；1.0.11 起表格可展示抖动，评分公式本身未改。
- Rithmic Paper Trading 15 个网关：由 `tools/gen_rithmic_nodes.py` 从 `tools/rithmic_params/` 生成 `src/rithmic_nodes.py`。只按网关服务器（`MML_LOC_BROK_ADDR`）评分（TCP **中位数** + 失败% × 20）；默认快速模式只测 15 个 broker，勾选「测全部地址」才测全部端点。有界并发最多 12 个。
- dxFeed：见 `src/dxfeed_nodes.py`。443 口测 TCP+TLS 握手（SNI 为域名，不校验证书、不发数据、不订阅、不需要账号）；6450 口只测 TCP。评分用中位数；443 与 6450 同时直连可用时按 1-RTT TCP 中位数同口径排名。合约表与登录口只显示不推荐。

测速窗口自 1.0.6 起，ATAS / Rithmic / dxFeed 共用同一套表格渲染。结果保存在 `%LOCALAPPDATA%\RithmPulse\nodetest.json`。只读建议，程序不改 ATAS 或代理设置。

## 构建与发版流水线

`build.bat` 先按 `VERSION.txt` 生成版本资源，再 `dotnet publish` LiveProbe，最后 PyInstaller 把对应的 `LiveProbe.exe`、`variant.txt`、`app.ico`、`VERSION.txt` 打进单文件。普通版 `SelfContained=false`；`dotnet` 版 `--self-contained true`，并打开单文件压缩与原生库自解压。

`archive-dist.ps1` 只归档普通版到 `releases\<版本>\`（该目录不入库）。同一版本号已有不同内容的二进制时拒绝覆盖，除非显式 `-Force`。

`ci.yml` 在 PR 与 `main` / `v1.0.11` 分支推送时跑 pytest，并构建框架依赖的 LiveProbe 执行 `--selftest` / `--once`（不发版）。`release.yml` 在推送 `v*` 标签时构建两个 exe，核验：FileVersion 与 `VERSION.txt` 一致、包内含 LiveProbe / VERSION / variant / 图标、`--version` 成功、`--selftest` 为 0、无 ATAS 时 `--once` 为 2、`-dotnet` 的 `hooks-dotnet` 里实质只有自包含的 `LiveProbe.exe`（ASCII 内容含 `"includedFrameworks"`，且体积不小于 20MB），普通版探针不含该标记。然后写出 `SHA256.txt` 并上传 Release。

## 当前待 Windows 实机确认的事项

仓库测试已经覆盖重发现保龄/退避、静默心跳、双源分桶、测速同口径，以及 slot 缓存 v6 的 LiveField 编解码（`LiveProbe --selftest`）。下面几项还需要在装有 ATAS 的 Windows 实机上确认，不能当成已经验收通过：

1. **ATAS 退出再打开**：探针应继续等待而不是因无进程退出；监视器每 3 秒 `ensure_running`；完整查找数秒。用户文档的预期是约数秒到十余秒恢复实时延迟，查找期间顶栏回退日志并显示「正在扫描」。
2. **Rithmic 断线重连**：若 dxFeed 仍在更新、Rithmic 旧对象停住超过 15 秒，会走种类缺口重找（再加上最短间隔、退避和查找耗时）。待确认的表现是约 15–60 秒恢复最新 Rithmic 延迟，且 dxFeed 延迟不丢、不闪回「正在扫描」。
3. **休市 / Last-Peak**：全员停滞 >60 秒应保持 `stale` 不反弹 `ok`；活跃行情下 Last/Peak 随 1Hz 跳动；探针重启后复用 v6 缓存应仍能实时重读 Last/Peak（不必再等完整查找）。

确认时应同时看 `%TEMP%\ATASX-liveprobe.log` 里是否出现 `rediscover why=kind_gap`（或 `stale` / `periodic`），以及新 slot 是否替换了旧地址、缓存头是否为 `v6`。
