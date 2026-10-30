# RithmPulse

一个只读的小窗口，盯着 ATAS 里 Rithmic 连接的状态和行情延迟。

- **只读**：不改连接设置，不启动、不重启 ATAS，不注入代码
- **不拖慢 ATAS**：探针优先级低于 ATAS，平时每秒只读一个数
- **单文件**：`RithmPulse-<版本>.exe`，双击即用

## 需要

- Windows 10 / 11 x64
- ATAS（使用 Rithmic 连接）
- 实时延迟：普通版需要 [.NET 8 运行时](https://dotnet.microsoft.com/download/dotnet/8.0)（x64，装桌面运行时也可以）；`-dotnet` 版自带运行时，不需要安装。读不到实时延迟时会回退到日志值，底栏写明原因

## 使用

## 下载哪个

每个版本的 Release 里有两个单文件 exe，功能完全相同，只差实时延迟探针要不要本机的 .NET：

| 文件 | 大小 | 适合 |
|------|------|------|
| `RithmPulse-<版本>.exe` | 约 12 MB | 已装 .NET 8 运行时 x64 的电脑（装了 ATAS 的电脑一般都有） |
| `RithmPulse-<版本>-dotnet.exe` | 约 45 MB | 没装 .NET 8、不想装，或普通版底栏提示“缺少 .NET 8 运行时 x64” |

拿不准就先用普通版；底栏出现“缺少 .NET 8 运行时 x64”再换 `-dotnet` 版。两个版本可以放在一起，探针部署到不同目录，互不覆盖。下载后核对同目录 `SHA256.txt`（两个文件都在里面）再双击运行。重复打开会把已有窗口提到前台。`-dotnet` 版底栏的版本号后面标着“内置 .NET”。

窗口内容：

| 位置 | 内容 |
|------|------|
| 顶栏左侧 | 总体状态（已连接 / 部分断开 / 已断开 / 连接中 / 等待日志）和行情延迟 |
| 顶栏右侧 | 延迟来源（实时 / 日志）和本次会话的登陆时长 |
| 左侧列表 | Market Data、Repository、Trading System、PnL 四个连接 |
| 右侧详情 | 选中连接的状态、失败原因、对端地址、配置域名；延迟的峰值、采样时间、近 5 分钟分布、本机时钟偏移 |
| 底栏 | 回退到日志时最前面写“读不到实时延迟：<原因>”，然后是后台错误计数、当前 rlog 文件、版本、延迟来源 |
| 详情“实时读不到的原因” | 底栏原因的完整说明和处理办法 |

左侧四个连接是固定版面，不滚动；右侧详情内容多时用滚轮滚动，每秒刷新不会把位置弹回顶部。

键盘：`↑` / `↓` 或 `1`–`4` 切换连接；`PgUp` / `PgDn` / `Home` / `End` 滚动详情；在详情里点一下后可以 `Ctrl+A` 全选、`Ctrl+C` 复制。

窗口大小、位置、是否最大化和选中的连接会在关窗时记住；上次的位置不在任何显示器上（例如拔掉了副屏）时只恢复大小。

延迟有两个来源：

1. **实时**：ATAS 在运行时，内置的 LiveProbe 只读附着 ATAS 进程，找到 `ConnectorLatencyAdapter`，之后每秒读一次行情延迟。数值 60 秒没变化视为停滞，不再当实时数使用
2. **日志**：ATAS 只在延迟异常或恢复时往 app 日志写一行。没有实时数时显示最近一条，并标出是多久之前的

行情延迟的含义大致是「本机收到时间 − 服务器时间戳」，所以本机时钟偏多少，读数就偏多少。详情页显示的「本机时钟偏移」用来判断这一点。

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
| `%TEMP%\ATASX-rithmic-live.txt` | 探针写出的实时延迟 |
| `%TEMP%\ATASX-rithmic-slot.txt` | 探针缓存的对象地址 |
| `%TEMP%\ATASX-liveprobe.log` | 探针日志，1MB 轮转 |
| `%TEMP%\RithmPulse.log` | 窗口的诊断日志，1MB 轮转 |
| `%TEMP%\RithmPulse.err` | 窗口启动失败时的错误详情 |

## 与旧版 RithmicWatch 的关系

RithmPulse 由 RithmicWatch 更名而来。下列运行时名字保持不变，用于和已安装的旧版兼容：

- 单实例互斥体 `Local\ATASXRithmicWatch`：新旧版共用，不会同时运行
- 探针互斥体 `Local\RithmicWatchLiveProbe`：机器上同时只有一个探针读 ATAS
- `%TEMP%\ATASX-rithmic-live.txt`、`ATASX-rithmic-slot.txt`、`ATASX-liveprobe.log`：探针和窗口之间约定的文件

旧版的 `%LOCALAPPDATA%\RithmicWatch\` 和 `%TEMP%\RithmicWatch.log` 不再使用，可以删除。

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
| 行情未连接（内存读数为 0） | ATAS 的 Rithmic 行情没连上 |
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
| `src/` | 窗口（`watch`）、采集（`collector`、`logtail`）、解析（`parse`）、探针管理（`live_attach`）、Win32（`winproc`、`winicon`）、诊断（`diag`）、读不到实时延迟的原因（`reasons`）、版本与发行包（`version`）、时钟（`sntp`）、界面状态与滚轮（`uistate`） |
| `probe/LiveProbe/` | .NET 8 只读探针（ClrMD） |
| `tests/` | pytest |
| `tools/gen_version_info.py` | 由 `VERSION.txt` 生成 exe 版本资源 |
| `.github/workflows/release.yml` | 发布流程 |

## 约束

- 只读：任何改动都不能改变 ATAS 的连接或行为
- 不能拖慢 ATAS：探针低优先级，扫描限速，稳态每秒一次小读
- 单个源文件不超过 500 行
