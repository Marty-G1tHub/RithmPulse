# RithmPulse

一个只读的小窗口，盯着 ATAS 里 Rithmic 连接的状态和行情延迟。

- **只读**：不改连接设置，不启动、不重启 ATAS，不注入代码
- **不拖慢 ATAS**：探针优先级低于 ATAS，平时每秒只读一个数
- **单文件**：`RithmPulse-<版本>.exe`，双击即用

## 需要

- Windows 10 / 11 x64
- ATAS（使用 Rithmic 连接）
- 实时延迟需要 [.NET 8 运行时](https://dotnet.microsoft.com/download/dotnet/8.0)（x64，装桌面运行时也可以）。没装也能用，只是延迟回退到日志值，窗口底部会提示

## 使用

从 Releases 下载 `RithmPulse-<版本>.exe`，核对同目录 `SHA256.txt` 后双击运行。重复打开会把已有窗口提到前台。

窗口内容：

| 位置 | 内容 |
|------|------|
| 顶栏左侧 | 总体状态（已连接 / 部分断开 / 已断开 / 连接中 / 等待日志）和行情延迟 |
| 顶栏右侧 | 延迟来源（实时 / 日志）和本次会话的登陆时长 |
| 左侧列表 | Market Data、Repository、Trading System、PnL 四个连接 |
| 右侧详情 | 选中连接的状态、失败原因、对端地址、配置域名；延迟的峰值、采样时间、近 5 分钟分布、本机时钟偏移 |
| 底栏 | 提示（权限不足、探针退出、后台错误计数）、当前 rlog 文件、版本、延迟来源 |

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
| `%LOCALAPPDATA%\RithmPulse\hooks\LiveProbe.exe` | 探针，从 exe 内释放；内容没变不重写 |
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

| 底栏 / 详情提示 | 原因与处理 |
|------|------|
| 无法读取 ATAS 进程（权限不足…） | ATAS 以管理员身份运行。用管理员身份运行本工具，或让 ATAS 以普通权限运行 |
| LiveProbe 退出码 …（可能缺少 .NET 8 运行时 x64） | 安装 .NET 8 运行时 x64 |
| 正在扫描 ATAS 内存 | 第一次在 ATAS 进程里找延迟对象，通常几秒到一分钟 |
| 内存里的延迟一分钟没变… | 可能连接已断或对象已失效；探针会自动重新查找，期间用日志值 |
| 行情连接已断开… | Market Data 断开时不显示实时数 |
| ATAS 未运行 | 只显示日志 |

## 从源码运行

```bat
python src\watch.py
python src\watch.py --check <rlog 路径> [app 日志路径]
python src\watch.py --version
```

只用 Python 标准库（3.12 测试过）。从源码运行时实时延迟需要先构建探针到 `hooks\LiveProbe.exe`。

## 构建

需要 Python 3.12、.NET 8 SDK：

```bat
python -m pip install -r requirements-build.txt
build.bat
```

产物在 `dist\RithmPulse.exe`，并归档到 `releases\<版本>\RithmPulse-<版本>.exe`（同版本号内容不同会拒绝覆盖）。

## 测试

```bat
python -m pytest -q tests
```

在 Linux / macOS 上测试会自动换上 Win32 垫片；界面测试需要 tkinter 和显示器（可用 `xvfb-run`）。

## 发版

1. 改 `VERSION.txt`（唯一版本号来源）
2. 在 `CHANGELOG.md` 写这一版的变化
3. 提交后打标签 `v<主>.<次>.<修>` 并推送；GitHub Actions 会在 Windows 上跑测试、构建单文件 exe、计算 SHA256，并上传到同名 Release

## 目录

| 路径 | 说明 |
|------|------|
| `src/` | 窗口（`watch`）、采集（`collector`、`logtail`）、解析（`parse`）、探针管理（`live_attach`）、Win32（`winproc`、`winicon`）、诊断（`diag`）、时钟（`sntp`）、界面状态与滚轮（`uistate`） |
| `probe/LiveProbe/` | .NET 8 只读探针（ClrMD） |
| `tests/` | pytest |
| `tools/gen_version_info.py` | 由 `VERSION.txt` 生成 exe 版本资源 |
| `.github/workflows/release.yml` | 发布流程 |

## 约束

- 只读：任何改动都不能改变 ATAS 的连接或行为
- 不能拖慢 ATAS：探针低优先级，扫描限速，稳态每秒一次小读
- 单个源文件不超过 500 行
