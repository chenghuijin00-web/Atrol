# Atrol

**Atrol** 是一款自托管的 Windows 远程控屏、多电脑统一管理与桌面协作控制台。手机或任意浏览器打开网页即可低延迟控屏、一键切换常用 AI/开发应用、创建限时访客分享链接，并支持访客弹幕与主机右下角实时观看人数提示。

## 低延迟主屏

主控台通过 HTTPS 或 localhost 打开时，支持 WebCodecs 的浏览器会请求 H.264。Windows Agent 按需启动 FFmpeg，使用 DXGI 采集主屏，依次尝试 Intel Quick Sync、NVIDIA NVENC、AMD AMF。Intel 路径使用 GPU 缩放，另外两条路径使用 CPU 缩放。视频通过现有 WebSocket 二进制传输。最后一位观看者退出后，Agent 结束编码进程。

省流、标准、高清的目标分别为 960 宽 15 FPS、1280 宽 30 FPS、1600 宽 30 FPS。副屏、访客分享、缺少编码器或浏览器解码失败时自动使用 WebP。同一显示器有多个观看者时共享一路画面，只要有人需要 WebP，该屏就使用 WebP。

Windows x64 安装 requirements-agent.txt 会一并安装 imageio-ffmpeg。已有环境可单独执行 `python -m pip install imageio-ffmpeg==0.6.0`，或把环境变量 `ATROL_FFMPEG` 指向支持 ddagrab 和硬件编码的 ffmpeg.exe。更新后重启服务端和 Agent，再刷新网页。Agent 日志中的 `[Agent] DXGI h264_qsv standard` 表示已启动标准档 Intel 硬编码。

## 核心特性

- **多电脑统一管理**：一台中心机托管所有设备，支持 6 位配对码一键接入多台 Windows 电脑，点击顶部设备胶囊秒切设备与主/副显示器。
- **零安装浏览器控屏**：基于 WebSocket 实时推流与自适应画质（省流 / 标准 / 高清），支持直接点屏、虚拟触控板、组合快捷键、中文免输入法直输。
- **全屏影院播放 & 移动端手势隔离**：主控台与访客页均支持一键全屏播放（兼容原生 Fullscreen 与 iOS Safari 全视口模式）；手机端双指捏合缩放（1×～3×）与双指平移完全隔离在画布内，绝不触发网页整页缩放或布局偏移。
- **快捷应用栏与常用语**：自动识别本机已安装的常用 AI Agent（T3 Code、ChatGPT、Codex、Claude、Cursor、VS Code、Trae 等）与办公应用，支持星标置顶、最近优先/手动排序、再次点击温和关闭窗口及按电脑隔离的常用语模板。
- **限时访客分享链接**：一键生成 **仅查看** 或 **键鼠控制** 权限的限时链接与二维码（5 / 15 / 30 / 60 分钟），免注册直接进入、单人独占、支持实时撤销。
- **实时弹幕 & 主机观看人数浮窗**：访客端（仅查看与键鼠控制均支持）可发送彩色弹幕，直接以穿透式透明浮窗显示在主电脑屏幕右下角，同时展示当前实时观看/控制人数。
- **可选桌面托盘应用 & Freefall AI 联动**：可编译为 Windows 原生 WebView2 托盘应用；若本机安装了 Freefall AI 引擎，还可直接启用多步视觉自动执行与高危远程审批（未安装 Freefall 时所有远程控屏、应用切换、分享与弹幕功能均完全独立可用）。

---

## 快速开始（新电脑拉取即用）

### 环境要求

- **Windows 10 / 11**
- **Python 3.11+**（[python.org](https://www.python.org/downloads/)，安装时勾选 *Add Python to PATH*）
- **Node.js 18+**（[nodejs.org](https://nodejs.org/)，仅中心机首次构建网页控制台需要）

### 一、在第一台电脑（中心机）一键启动

```powershell
git clone https://github.com/chenghuijin00-web/Atrol.git
cd Atrol
.\start-all.cmd
```

首次运行 `start-all.cmd` 会自动调用 `setup.cmd` 完成：
1. 创建本地虚拟环境 `.venv` 并安装 `requirements.txt`；
2. 安装并构建 `web/` 前端静态资源；
3. 启动中心服务（默认 `http://127.0.0.1:18765`）并打开浏览器控制台。

随后按页面提示完成两步即可使用：
1. **创建管理员账号**：首次初始化允许注册首个账号，创建后自动关闭公开注册以保障公网安全。
2. **配对本机**：进入「设备 → 配对电脑」，选择「本机」地址，复制 6 位配对码后双击 `pair-agent.cmd` 完成配对。此后只需双击 `start-all.cmd` 即可自动拉起中心服务与本机 Agent。

### 二、添加更多被控 Windows 电脑

无需在第二台电脑重新部署中心服务，两种方式任选其一：

- **方式 A（推荐，最轻便）**：在中心网页进入「设备 → 配对电脑」，点击 **下载 Windows 电脑端（Atrol-Agent.zip）** 解压到目标电脑，安装依赖 `pip install -r requirements-agent.txt`，再双击 `pair-agent.cmd` 输入中心地址（局域网或公网 HTTPS）与 6 位配对码即可。
- **方式 B（克隆仓库）**：目标电脑同样 `git clone` 本仓库，运行 `pip install -r requirements-agent.txt` 后双击 `pair-agent.cmd`。

以后被控电脑只需运行 `start-agent.cmd` 即可自动上线。

---

## 手机远程访问与公网穿透

- **同一局域网 Wi-Fi**：点击控制台右上角「手机公网 / 手机远程」，手机扫描局域网二维码即可直接访问。
- **外网 / 5G 随时控制**：
  - **cpolar**：安装并登录 cpolar 后，中心服务默认在 `FFR_AUTO_PUBLIC=1` 下自动拉起 HTTPS 隧道并在右上角展示二维码；也可单独运行 `start-public.cmd`。
  - **Cloudflare Tunnel / Tailscale / 自有域名反代**：将外部 HTTPS 域名反代至本机 `18765`（需透传 WebSocket 与 `X-Forwarded-Proto` / `X-Forwarded-Host`），并通过环境变量 `FFR_PUBLIC_URL=https://your-domain.com` 指定固定公网地址（参考 `.env.example`）。

---

## 可选：编译 Windows 桌面托盘应用（EXE）

本机具备 Edge WebView2 运行时（Windows 11 默认自带）与 .NET Framework 4.x 时，可一键编译桌面窗口托盘程序：

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File desktop\build.ps1
```

编译后可按用途选择启动方式。

- **平时只用手机控制**，双击 `start-tray.cmd`。它会启动中心服务和已配对的本机 Agent，首次打开面板时才加载 WebView2。右键托盘图标选择「登录 Windows 后自动启动」也使用这个模式。
- **需要电脑面板**，双击 `FreefallRemote.exe` 或托盘图标。面板默认暂停本机画面，点「开启本机预览」可恢复。手机和其他电脑的画面照常显示。
- 最小化会保留面板状态并请求浏览器降低内存占用。若暂时不需要面板，可右键托盘图标选择「退出面板（保留远程服务）」以释放浏览器进程。

---

## 目录结构

```text
Atrol/
├── server/                 # Starlette + WebSocket 中心服务、账号/设备库、临时访客分享、隧道管理
├── agent/                  # Windows 电脑端 Agent（抓屏、Win32 SendInput 控键鼠、应用管理、右下角弹幕与人数浮窗）
├── web/                    # Vue 3 + Vite + TypeScript 响应式控制台与访客共享页面
├── desktop/                # 可选 Windows WebView2 桌面托盘封装源码与编译脚本
├── tests/                  # Python & Playwright 自动化测试
├── setup.cmd               # 首次环境初始化（.venv + pip + 前端构建）
├── start-all.cmd           # 一键启动中心服务与本机 Agent
├── start-server.cmd        # 单独启动中心服务
├── start-agent.cmd         # 启动被控电脑 Agent
├── pair-agent.cmd          # 交互式配对向导
├── requirements.txt        # 中心机 + Agent 完整依赖
└── requirements-agent.txt  # 仅被控电脑 Agent 轻量依赖
```

## 安全说明

- 所有运行时数据（SQLite 数据库、主密钥、设备凭证、日志）均保存在本地 `data/` 目录，已在 `.gitignore` 中严格忽略，绝不随代码提交。
- 首个账号创建后默认关闭公开注册（`FFR_ALLOW_REGISTER=0`）；需要多账号时再显式设置 `FFR_ALLOW_REGISTER=1`。
- 访客「键鼠控制」链接可操作整台电脑桌面，请仅分享给可信对象，并在使用后随时在「访客分享」列表点击撤销。
- 默认以普通用户权限运行 Agent；仅在可信电脑确需操作管理员窗口时，可手动运行 `start-agent-admin.cmd`。

## License

[MIT](./LICENSE)
