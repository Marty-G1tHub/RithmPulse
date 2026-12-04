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

| 用途 | 名称 |
|------|------|
| 窗口单实例互斥体 | `Local\ATASXRithmicWatch`（`src/watch.py` 的 `MUTEX_NAME`） |
| 探针单实例互斥体 | `Local\RithmicWatchLiveProbe`（`live_attach.PROBE_MUTEX` 与 `Program.MutexName`） |
| 实时延迟文件 | `%TEMP%\ATASX-rithmic-live.txt` |
| 对象地址缓存 | `%TEMP%\ATASX-rithmic-slot.txt` |
| 探针日志 | `%TEMP%\ATASX-liveprobe.log` |

不要在 `README.md` 里增加「与旧版」关系章节；用户文档只描述当前产品行为。

## LiveProbe 工作机制（1.0.11 修订）

核心文件：

| 文件 | 职责 |
|------|------|
| `Program.cs` | 入口、守护循环、1Hz 采样（含 `LiveField`）、无 BOM UTF-8 写 live / 缓存、静默与扫描心跳 |
| `Finder.cs` | ClrMD 查找适配器、认连接器名、定位 `LiveField`（Last/Peak 字段描述符）、堆扫描回退 |
| `FeedName.cs` | 连接器名白名单、种类归类、last/peak 合理性；`--selftest` |
| `Rescan.cs` | 重发现策略、退避曲线、`PruneTracker` 保龄、整表替换、`IncompatibleGraceMs`；`--selftest` |
| `ProbeLog.cs` | 探针日志，超过 1MB 轮转一份 |

关键变化（1.0.11）：

- **保龄与退避**：`Rediscover` 改用 `Rescan.PruneTracker` 仅移除已消失地址，保留存活地址的 `ChangedAt`，彻底消除“60 秒僵尸值被 `tracker.Clear()` 洗白成 `ok`”的死循环。连续未发现新对象时按 `5s → 15s → 30s → 60s → 120s` 退避。
- **重连不失忆**：`expectedKinds` 同 PID 内使用 `UnionWith` 并集，短暂断连重连期间不会遗忘 Rithmic。
- **静默后台重发现**：当前仍有新鲜活源（`periodic` 或部分 `kind_gap`）时，重发现期间使用 `LiveBeat.KeepAlive` 每秒继续读当前 slot 写 live（`Dispose()` 在修改 `slots`/`tracker` 前先 `Join` 心跳线程，无竞态），前台不再每 2 分钟闪回“正在扫描”。
- **停止不兼容空转**：删除 `failed >= 3` 绕过；`Incompatible` 需过 15 秒启动宽限期才锁定，锁定后不再循环扫堆。
- **实时 `Last`/`Peak`**：`Finder` 记录 `LiveField(Obj, Mt, Offset, Kind)`，`ReadLiveField` 每秒校验方法表后实时 `ReadProcessMemory`；移除了扫描期静态 `Median` 回填；缓存不再存冻结 `last`/`peak`。
- **UTF-8 落盘**：`AtomicWrite` 与 `ReadCache` 改用无 BOM UTF-8，支持非 ASCII 连接器名。

## 监视器与测速（1.0.11 修订）

- `collector.py`：`LiveWatcher` 改在 `Collector.poll()` 过滤 `rithmic_down` 后按源分桶记录 5 分钟历史；纯 dxFeed 实时会话标 `dxfeed_only=True` 并独立计会话时长，顶栏显示「dxFeed 已连接」。
- `live_attach.py`：`ensure_running()` 先判断 `self._proc is not None` 再调 `process_running(ATAS_IMAGE)`，稳态零全系统进程快照。
- `winproc.py`：`focus_window` 精确查找失败时走 `EnumWindows` 匹配 `RithmPulse` / `RithmicWatch` 前缀，跨版本可唤醒已有窗口。
- `sntp.py`：优先查询 `sntp.atas.net` 并过滤 RTT > 500 ms 的失真样本。
- `rithmictest.py` & `dxfeedtest.py`：评分改用中位数抗冷启动尖峰并展示抖动；dxFeed 跨协议（443 TLS vs 6450 TCP）直连时按 1-RTT TCP 中位数同口径排名；Rithmic 默认快速模式仅测 15 个 broker（测速窗提供「测全部地址」复选框），并标注 Colo 75 聚合/非聚合区别。
- `nodewin.py`：Rithmic / dxFeed 进度事件原地更新标签文字，不再反复销毁重建整表；支持点击单个网关行按需展开。
- `tests/feed_name_cases.json`：共享白名单与归类用例，锁定 Python `parse.py` 与 C# `FeedName.cs` 关键词一致。
