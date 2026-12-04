# AGENTS.md

任意新 Agent 接手 RithmPulse 的标准冷启动入口。先读本文件，再按下方阅读顺序补齐细节。本仓库即全部研究和工作的依据；不要依赖聊天记录或仓库以外的本地资料。

当前版本：`VERSION.txt` 为 **1.0.11.0**，对应 git 标签 `v1.0.11`。

## 阅读顺序

1. 本文件（定位、红线、待办、命令）
2. `README.md`（面向终端用户的产品说明；不要改其结构，尤其不要增加「与旧版」关系章节）
3. `CHANGELOG.md`（按版本记录的功能与修复）
4. `docs/HANDOFF.md`（LiveProbe 机制、v1.0.7–v1.0.11 技术决策、构建与兼容约定）

改代码前，再打开对应源文件核对，不要凭记忆推断类名、偏移或阈值。

## 产品定位与边界

Windows 10/11 x64 上的**只读**延迟监测与服务器测速工具，覆盖 ATAS 里的 Rithmic 和 / 或 dxFeed 行情连接。

- 只看盘、不下单，不改连接设置，不启动、不重启 ATAS，不注入代码
- 不拖慢 ATAS：探针低于 ATAS 的优先级，稳态每秒只读一次
- 纯单文件 exe 分发：用户双击即用，不附带外置节点配置

实时延迟来自内置 LiveProbe（ClrMD 只读附着 `OFT.PlatformX` 进程，读 `ConnectorLatencyAdapter`）。读不到时回退 ATAS app 日志。节点测速给出只读建议，换节点必须由用户在 ATAS 里自行操作。

## 硬性约束（必须遵守）

1. **每次发布必须产出两个单文件 Windows exe**，功能相同：
   - `RithmPulse-<版本>.exe`：普通版，LiveProbe 依赖本机 .NET 8 运行时 x64
   - `RithmPulse-<版本>-dotnet.exe`：自带 .NET 运行时
   - 同目录附 `SHA256.txt`，两个文件都要列入并核对
2. **无外置节点配置**：自 v1.0.4 起不再用 `nodes.json` 覆盖。ATAS 节点、Rithmic 网关、dxFeed 服务器列表全部内嵌在程序中，即使磁盘上有 `nodes.json` 也忽略。地址变化只能改内置表并随新版本发布。
3. **兼容运行时名称不得改**：单实例互斥体 `Local\ATASXRithmicWatch`、探针互斥体 `Local\RithmicWatchLiveProbe`、以及 `%TEMP%\ATASX-rithmic-live.txt`、`%TEMP%\ATASX-rithmic-slot.txt`、`%TEMP%\ATASX-liveprobe.log`。改名会破坏与已安装旧构建、以及 Python 监视器与探针之间的约定。`tests/test_misc.py` 会锁定这些字符串。
4. **`README.md` 禁止增加「与旧版 RithmicWatch 的关系」章节**。这是面向用户文档的长期约束。兼容名称只写在本文件和 `docs/HANDOFF.md`，不要以旧版关系章节的形式写进 README。
5. **节点测速 UI 自 v1.0.6 起统一为 ATAS 表格风格**（同一套列、字体、行高、颜色），不要把某一段改回独立等宽文本框。
6. **Git：禁止 force push，禁止 `--no-verify`，禁止 amend 已经推送的 commit。**
7. **只读红线**：任何改动都不能改变 ATAS 的连接或行为。
8. **版本号唯一来源是根目录 `VERSION.txt`**（`a.b.c.d`）。exe 文件版本、LiveProbe 版本、窗口标题都从它生成，不要在源码里再写死一份。
9. **脱敏入库**：不要把密钥、token、账号、本机绝对路径、个人背景，或仓库以外的本地历史/私密工具写进本仓库。

`README.md` 还写了「单个源文件不超过 500 行」。这是既有编码约束；当前已有若干文件超过该上限（例如 `src/watch.py`、`src/nodewin.py`、生成的 `src/rithmic_nodes.py`、`probe/LiveProbe/Program.cs`、`Finder.cs`、`src/nodetest.py`）。新增代码应尽量遵守，避免把已超限文件再明显拉长。

## 目录地图

| 路径 | 说明 |
|------|------|
| `src/watch.py` | 主窗口；单实例互斥体；纯 dxFeed 会话顶栏状态；读取线程里定期 `ensure_running` |
| `src/collector.py` | 合成 rlog / app 日志 / live 文件快照；按源分桶 5 分钟统计与旧值抑制 |
| `src/parse.py` | rlog / app / live 解析；`looks_like_feed` / `feed_kind` 与探针白名单一致（见 `tests/feed_name_cases.json`） |
| `src/live_attach.py` | 部署并拉起 LiveProbe（`--parent`）；自有探针存活时不扫进程 |
| `src/reasons.py` | 读不到实时延迟时的底栏 / 详情原因 |
| `src/nodetest.py`、`rithmictest.py`、`dxfeedtest.py`、`nodewin.py` | 节点测速与测速窗口（中位数+抖动、dxFeed 1-RTT 同口径、Rithmic 快速/全量模式） |
| `src/rithmic_nodes.py` | 由脚本生成的内置 Rithmic 网关表，不要手改 |
| `src/dxfeed_nodes.py` | 内置 dxFeed 地址 |
| `probe/LiveProbe/` | .NET 8 只读探针（ClrMD + 1Hz `LiveField` 实时读取） |
| `tests/` | pytest + `feed_name_cases.json`；非 Windows 下用 Win32 垫片 |
| `tools/gen_rithmic_nodes.py`、`tools/rithmic_params/` | 从参数文件生成网关表 |
| `tools/gen_version_info.py` | 由 `VERSION.txt` 生成 exe 版本资源 |
| `build.bat`、`archive-dist.ps1`、`launch.bat` | 本地构建、普通版归档、启动 |
| `.github/workflows/release.yml` | 打 `v*` 标签后在 Windows 上测试、双 exe 构建、SHA256、上传 Release |

## 冷启动：测试

在 Linux / macOS 上（环境里通常只有 `python3`，没有 `python`）必须用下面这条，避免在工作树留下 `__pycache__` / `.pytest_cache`：

```bash
PYTHONDONTWRITEBYTECODE=1 python3 -m pytest -q -p no:cacheprovider tests
```

Windows 上：

```bat
python -m pytest -q tests
```

改 LiveProbe 重发现或连接器名规则后，还须在 Windows 上运行 `LiveProbe.exe --selftest`（CI 发版也会跑）。仓库内的 pytest 不编译 C# 探针。

## 冷启动：本地构建（Windows）

需要 Python 3.12 和 .NET 8 SDK：

```bat
python -m pip install -r requirements-build.txt
build.bat            :: 普通版 -> dist\RithmPulse.exe，并尝试归档到 releases\<版本>\
build.bat dotnet     :: 自带 .NET 版 -> dist\RithmPulse-dotnet.exe（不归档）
build.bat noarchive  :: 只构建普通版，供 CI 使用
```

## 发版流程

1. 只改 `VERSION.txt`（`a.b.c.d`）
2. 在 `CHANGELOG.md` 写这一版的变化
3. 正常提交（不要 `--no-verify`、不要 amend 已推送的 commit）
4. 打标签 `v<主>.<次>.<修>`（由 `VERSION.txt` 前三段推出，例如 `1.0.11.0` → `v1.0.11`）并推送标签
5. GitHub Actions `.github/workflows/release.yml` 在 `windows-latest` 上跑测试、构建两个 exe、检查版本资源与打包内容、跑探针 `--selftest` 和 `--once`（无 ATAS 时期望退出码 2）、确认 `-dotnet` 探针自包含、计算 SHA256，并上传到同名 Release
6. 下载 Release 中的两个 exe 与 `SHA256.txt`，本地再核一次哈希后再分发

## 当前状态与待办

截至 1.0.11.0，自动化测试覆盖重发现保龄/退避、静默心跳、双源分桶统计、纯 dxFeed 状态、中位数+抖动、dxFeed 1-RTT 同口径与 Rithmic 快速模式。以下项目仍需在装有 ATAS 的 Windows 实机确认：

1. ATAS 退出再打开后，实时延迟约数秒到十余秒恢复
2. Rithmic 断线重连后，约 15–60 秒恢复最新延迟，且 dxFeed 不断流、不闪回“正在扫描”
3. 休市 / 全员停滞 >60 秒时，保持 `stale` 不反弹回 `ok`；`Last` / `Peak` 在活跃行情下随 1Hz 采样实时跳动
