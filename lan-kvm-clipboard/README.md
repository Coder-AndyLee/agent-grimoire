# lan-kvm-clipboard

> 用开源工具 **Deskflow** 一键搞定同一局域网内 Windows / macOS 跨设备键鼠共享与剪贴板同步，并配套 **Hammerspoon** 实现 macOS 端鼠标侧键/中键切换桌面与调度中心手势，附可直接照做的 5 分钟速查指南与脱敏配置模板。

[← 返回仓库总目录](../README.md)

## 5 分钟手动配置速查指南（可直接照做）

> **工作原理**：两台电脑连在同一个 Wi-Fi / 路由器局域网下，鼠标滑出主控机屏幕边缘即无缝切到另一台设备，按键与剪贴板通过局域网 TLS 加密直连，不经过任何云端。

```text
+---------------------------+    同一局域网 TLS 加密 (TCP 24800)    +---------------------------+
|  主控机 Server (接键鼠)    | <==================================> |  被控机 Client (例如 Mac)  |
|  Windows / macOS / Linux  |      键鼠控制 + 跨设备剪贴板同步       |  macOS / Windows / Linux  |
+---------------------------+                                      +---------------------------+
```

### 第 1 步：双端下载安装 Deskflow

确保两台电脑安装同一大版本（推荐官方最新稳定版）：

- **Windows（主控机）**：
  - 命令行安装：`winget install --id=Deskflow.Deskflow -e`
  - 手动安装：前往 [Deskflow Releases](https://github.com/deskflow/deskflow/releases) 下载 `deskflow-*-win-x64.msi`（需系统已有 Microsoft Visual C++ 运行库）。
  - *自定义安装到非系统盘*：`msiexec /i "deskflow-x.x.x-win-x64.msi" INSTALL_ROOT="<自定义目录>"`
- **macOS（被控机）**：
  - Homebrew 安装（推荐）：
    ```bash
    brew tap deskflow/homebrew-tap
    brew install deskflow
    ```
  - 手动安装：从同一发布页下载 `arm64`（M 系列芯片）或 `x86_64`（Intel）安装包，拖入“应用程序”。
  - **解除首次未签名拦截**（若提示“文件已损坏”，在 Mac 终端执行）：
    ```bash
    xattr -dr com.apple.quarantine /Applications/Deskflow.app
    ```

### 第 2 步：双端配对连通（手动点击 4 步）

1. **记下被控机屏幕名**：打开 Mac 端 Deskflow，选择 **Client（使用另一台电脑的键鼠）**，记下界面顶部显示的本机名称（`<MAC_SCREEN_NAME>`，区分大小写）。
2. **主控机摆好屏幕位置**：打开 Windows 端 Deskflow，选择 **Server（共享这台电脑的键鼠）**，记下界面显示的局域网 IP（`<PC_LAN_IP>`）；点击 **Configure（配置）**，把右上角屏幕图标拖到本机屏幕对应的物理方向（左/右），双击填入 `<MAC_SCREEN_NAME>` 保存。
3. **启动并信任指纹**：先点 Windows 端 **Start**，再在 Mac 端服务端地址填入 `<PC_LAN_IP>` 点 **Start**；首次连接两边核对 TLS 指纹一致后点 **Accept / 信任**。
4. **放行系统权限**：
   - **macOS**：打开「系统设置 → 隐私与安全性 → 辅助功能」勾选 **Deskflow**（若弹出“本地网络”权限同样点允许）。
   - **Windows**：若弹出防火墙提示，勾选放行专用/公用网络。

### 第 3 步：跨平台必调 4 项（解决 90% 难用痛点）

> 修改配置文件前建议先**彻底退出 Deskflow 界面窗口**并备份原文件，改完后再重新打开，防止界面退出时把改动覆盖回去。
> - Windows 配置文件：`%APPDATA%\Deskflow\Deskflow.conf`
> - macOS 配置文件：`~/Library/Deskflow/Deskflow.conf`（可直接参考脱敏模板 [`templates/deskflow-client-macos.conf.template`](./templates/deskflow-client-macos.conf.template)）

1. **Mac 专属键位映射**（仅改 Windows 端 `[computer_<MAC_SCREEN_NAME>]`，不影响 Windows 本机）：
   - **方案 A（贴近 Mac 键位位置，推荐）**：`Alt → Command (⌘)`、`Win → Option (⌥)`、`Ctrl → Control (⌃)`
     ```ini
     modifierAlt=super
     modifierSuper=alt
     modifierCtrl=ctrl
     ```
   - **方案 B（沿用 Windows `Ctrl+C/V` 习惯）**：`Ctrl → Command (⌘)`、`Win → Control (⌃)`、`Alt → Option (⌥)`
     ```ini
     modifierCtrl=super
     modifierSuper=ctrl
     modifierAlt=alt
     ```
2. **关闭语言自动同步**（防止 Windows 中文布局导致 Mac 弹窗或中英文错乱）：
   - 在 **macOS 客户端** `~/Library/Deskflow/Deskflow.conf` 的 `[client]` 段设置 `languageSync=false` 并重启 Mac 端。
3. **调大剪贴板上限 & 微调切屏延迟**（Windows 端 `[server]` 段）：
   ```ini
   enableClipboard=true
   clipboardSize=16        # 默认 3MB 贴高清截图易失败，16MB 兼顾截图与过屏流畅度
   enableSwitchDelay=true
   switchDelay=25          # 单位 ms；防误触可设 50~150，想要瞬切设 enableSwitchDelay=false
   ```
   - **防跑偏锁屏**：默认按键盘 **`Scroll Lock`** 可一键把光标锁在当前屏幕（玩游戏/全屏看视频很实用），再按一次解锁。
4. **双端开机自启 & 防 IP 变动**：
   - **Windows 端**：`[gui]` 段加 `autoHide=true`，将 `deskflow.exe` 快捷方式放进 `shell:startup`，开机自动缩进托盘。
   - **macOS 端**：将 `/Applications/Deskflow.app` 加入「系统设置 → 通用 → 登录项与扩展」，配合 `startCoreWithGui=true` 解锁进桌面即自动重连（开机输密码界面受系统限制暂不可接管）。
   - **防 DHCP 换 IP**：在路由器后台将主控机 MAC 绑定固定局域网 IP；或免登路由器，将客户端 `remoteHost` 改为 `<主控机名>.local` 走局域网 mDNS 自动跟进 IP（须保留 `.local`，避免裸主机名被 TUN 代理劫持为 `198.18.x.x`）。

### 第 4 步：macOS 端鼠标侧键与中键手势（Deskflow + Hammerspoon，免费开源）

当鼠标插在 Windows 主控机、通过 Deskflow 控 Mac 时，想用侧键切左右桌面、按下滚轮代替四指向上开调度中心，推荐在 **macOS 端**使用 **Hammerspoon**，而不是 Mac Mouse Fix 或服务端 Deskflow 映射：

- **为什么不用 Mac Mouse Fix**：Mac Mouse Fix 底层只监听直连 Mac 的物理硬件鼠标，无法捕获 Deskflow 通过网络软件注入的侧键点击。
- **为什么不配在服务端 Deskflow**：Deskflow 服务端热键会全局拦截所有屏幕，导致在 Windows 本机正常使用中键和侧键时也被抢走。
- **Hammerspoon 方案优势**：完全免费开源，仅在 Mac 端运行 Deskflow 时生效，光标回到 Windows 后完全无影响。

**快速启用 3 步**：

1. **安装 Hammerspoon**：
   - Homebrew：`brew install --cask hammerspoon`
   - 手动安装：前往 [Hammerspoon Releases](https://github.com/Hammerspoon/hammerspoon/releases) 下载 `Hammerspoon-*.zip` 解压拖入“应用程序”。
2. **放置脱敏脚本**（位于 [`templates/hammerspoon-deskflow-mouse.lua`](./templates/hammerspoon-deskflow-mouse.lua)）：
   - 若本机还没有 `~/.hammerspoon/init.lua`：
     ```bash
     mkdir -p ~/.hammerspoon
     cp ./lan-kvm-clipboard/templates/hammerspoon-deskflow-mouse.lua ~/.hammerspoon/init.lua
     ```
   - 若本机已有自定义 `init.lua`：复制到 `~/.hammerspoon/deskflow-mouse.lua`，并在现有 `init.lua` 末尾加一行 `require("deskflow-mouse")`。
3. **开启权限并测试**：
   - 打开 **Hammerspoon**，前往 **系统设置 → 隐私与安全性 → 辅助功能** 勾选 **Hammerspoon**，然后重启 Hammerspoon 即可生效。

**内置默认映射**（也可在菜单栏 `🖱️` 一键暂停、互换上下侧键或查看按键编号）：

| 鼠标按键 | 默认编号 | 触发动作 |
| :--- | :---: | :--- |
| **上侧键** | `4` | 切换到右边桌面（`Control + →`） |
| **下侧键** | `3` | 切换到左边桌面（`Control + ←`） |
| **按下滚轮（中键）** | `2` | 打开/关闭调度中心，替代四指向上 |

### 第 5 步：剪贴板进阶方案与防冲突说明

- **日常文本、代码、高清截图**：直接用 Deskflow 内置剪贴板（上限调至 `16–32 MB`）即可，体验最省心。
- **需要跨机传文件、剪贴板历史或 OCR**：可改用纯局域网开源剪贴板工具 **[CrossPaste](https://github.com/CrossPaste/crosspaste-desktop)**；若同时使用 Deskflow 控键鼠，请将 Deskflow 的 `enableClipboard` 设为 `false`，避免两个工具互相抢占剪贴板。

### 隐私与安全说明

- Deskflow 全程在**本地局域网内通过 TLS 加密通信**，无需注册账号，不上传任何按键或剪贴板数据到云端。
- 唯一外联请求是可选的启动版本检查（`[gui]` 下 `enableUpdateCheck=true`），如希望完全零外联可改为 `false`。

---

## 适用场景

- 桌面上同时摆放 Windows PC 与 MacBook（或 Linux），希望只用一套键盘鼠标自由滑屏切换，并支持跨设备复制粘贴。
- 需要让 AI Agent 自动完成双端下载、校验安装、代理/防火墙排查、macOS 修饰键映射与切屏手感调优。
- 跨机切换时遇到快捷键不顺手、输入法乱切、大截图粘贴失败或换网断连等问题，希望一次性排查到位。

## 前置条件

- 两台设备连接在**同一局域网 / 同一路由器网段**下（若本机开了代理或 TUN 虚拟网卡，需确保私有局域网网段走直连）。
- Windows 10/11（建议有 `winget` 与 VC++ 运行库）；macOS 13+（建议有 Homebrew）。

---

## Clone 后如何生效

先克隆所属合集仓库到本地：

```bash
git clone https://github.com/Coder-AndyLee/agent-grimoire.git
cd agent-grimoire
```

### 方式 A：直接让你的 Agent 帮你安装（推荐）

在克隆后的仓库根目录打开你的 Agent（Antigravity、Codex、Claude Code、Cursor 等），直接复制发送：

> 请阅读 `lan-kvm-clipboard/README.md`，识别你当前所属的 Agent 类型，先用 `bash scripts/install.sh --target <对应目标> --skill lan-kvm-clipboard --dry-run` 预览安装计划并向我确认目标路径（不要覆盖我已有的同名自定义配置）；我确认后再执行安装，并验证 `lan-kvm-clipboard` 已生效。

**不想安装、只想临时试用？** 直接发送：

> 请阅读 `lan-kvm-clipboard/SKILL.md` 并按其中的步骤帮我在这台电脑安装配置 Deskflow，实现 Windows PC 与 MacBook 的键鼠共享和剪贴板同步。

### 方式 B：命令行单独安装本项

```bash
# 1. 先预览（不改文件）
bash scripts/install.sh --target agy --skill lan-kvm-clipboard --dry-run

# 2. 按你使用的 Agent 执行安装（支持 agy / agents / codex / claude / cursor / project / claude-project / all）
bash scripts/install.sh --target agy --skill lan-kvm-clipboard
# Claude Code: bash scripts/install.sh --target claude --skill lan-kvm-clipboard
# Codex:       bash scripts/install.sh --target agents --skill lan-kvm-clipboard
# Cursor:      bash scripts/install.sh --target cursor --skill lan-kvm-clipboard
# 多端同步软链: 在命令后追加 --mode link
```

#### 各 Agent 安装路径速查

| `--target` | 目标路径 | 适用 Agent |
| :--- | :--- | :--- |
| `agy` | `~/.gemini/config/skills` | Antigravity 全局（自动发现） |
| `agents` | `~/.agents/skills` | Codex 全局 / 多 Agent 共享源（AGY 需在 `~/.gemini/config/skills.json` 登记 `"path": "~/.agents/skills"`） |
| `codex` | `~/.codex/skills` | Codex 本地技能目录 |
| `claude` | `~/.claude/skills` | Claude Code 全局 |
| `cursor` | `~/.cursor/skills` | Cursor 全局 |
| `project` | `<project>/.agents/skills` | Antigravity / Codex / Cursor 单项目 |
| `claude-project` | `<project>/.claude/skills` | Claude Code 单项目 |

<details>
<summary>手动复制命令（macOS / Linux / Windows PowerShell）</summary>

```bash
# macOS / Linux（按需替换目标目录）
mkdir -p ~/.gemini/config/skills
cp -RL ./lan-kvm-clipboard ~/.gemini/config/skills/lan-kvm-clipboard
```

```powershell
# Windows PowerShell
New-Item -ItemType Directory -Force "$HOME\.agents\skills" | Out-Null
Copy-Item -Recurse -Force ".\lan-kvm-clipboard" "$HOME\.agents\skills\lan-kvm-clipboard"
```

</details>

---

## 验证是否生效

新开一轮 Agent 对话，任选一种方式验收：
1. 输入 `/lan-kvm-clipboard`（或直接点名 `lan-kvm-clipboard`）。
2. 发送：`请检查你当前可用的 skills 列表，确认 lan-kvm-clipboard 是否已加载，并简述它的触发条件。`

## 使用示例

- “帮我在这台 Windows 电脑装好 Deskflow 作为主控机，并给我一段可直接发给 Mac 端 Agent 的安装配置 Prompt。”
- “优化我本机 Deskflow 服务端配置：把 Win 键盘的 Alt 映射到 Mac 的 Command，切屏延迟调到 25ms，剪贴板上限改到 16MB。”
- “我通过 Deskflow 跨屏控制 Mac，帮我按 `lan-kvm-clipboard` 安装配置 Hammerspoon，实现上侧键切右桌面、下侧键切左桌面、中键开调度中心，且不影响 Windows 端。”

## 更新与卸载

- **更新**：`git pull` 后，若为 `copy` 模式重跑 `bash scripts/install.sh --target <目标> --skill lan-kvm-clipboard --force`；`link` 模式拉取即生效。
- **卸载**：`bash scripts/install.sh --target <目标> --skill lan-kvm-clipboard --uninstall`

## 不改系统设置的预检

打开模板确认服务端和屏幕名仍为占位符，核对操控端与被控端角色。保留已有配置。已存在 Hammerspoon 入口时只规划独立模块的引用。首次配对先从两台设备核对指纹。跨设备剪贴板已有其他工具接管时，先选定一个同步来源，用无敏感内容的短文本验证两个方向。
