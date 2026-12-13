---
name: lan-kvm-clipboard
description: 在同一局域网内配置跨平台（Windows/macOS/Linux）键鼠共享与剪贴板同步（以开源 Deskflow 为主、CrossPaste 为纯剪贴板备选）。用于安装双端软件、生成跨机交接 Prompt、配置 macOS 专属修饰键映射、关闭跨平台键盘语言同步、调优切屏延迟与剪贴板上限、以及排查防火墙/代理/DHCP 断连问题。
---

# 跨设备键鼠控制与剪贴板同步（Deskflow）

通过开源软件 KVM **Deskflow**（`deskflow/deskflow`），让同一局域网下的 Windows / macOS / Linux 设备共用一套键鼠并加密同步剪贴板。

> **改动门禁**：修改本机配置文件、开机自启项或防火墙规则前，先备份现有配置并列出改动明细请用户确认，获批后再执行。

## 执行步骤

### 1. 选型确认与环境预检

1. **确认方案**：
   - **键鼠 + 剪贴板一体化（默认首选）**：使用 [Deskflow](https://github.com/deskflow/deskflow)（TLS 局域网直连加密，无需云端，内置剪贴板同步）。
   - **仅需剪贴板同步，或需传文件/剪贴板历史/OCR**：推荐 [CrossPaste](https://github.com/CrossPaste/crosspaste-desktop)。若与 Deskflow 共存，须将 Deskflow 的 `enableClipboard` 设为 `false`，避免双工具互抢剪贴板。
   - **避坑提醒**：`Barrier` 已基本停更；微软 `Mouse without Borders` 不支持 macOS。
2. **只读采集主控机环境**（合并单次脚本）：
   - 获取主控机局域网 IPv4、主机名、网卡 MAC 地址、默认网关及 IP 分配方式（DHCP/静态）。
   - 检查本机代理/VPN/TUN 虚拟网卡与路由表，确认目标局域网网段走直连不进隧道。
   - 检查包管理器（Windows `winget` / macOS `brew`）、系统运行库（Windows 需 VC++ Redistributable）及默认端口 `24800` 占用情况。

**完成标准**：已确定主控机（插键鼠的 Server）与被控机（Client）角色、局域网 IP 与网络直连状态。

### 2. 双端下载安装与跨机交接

1. **Windows 端安装**：
   - 优先执行 `winget install --id=Deskflow.Deskflow -e`。
   - 若用户使用本地代理且 `winget` 下载卡住，改用 `curl.exe --proxy <代理地址>` 从 GitHub Releases 下载对应 `.msi`，对照 `winget show --id Deskflow.Deskflow -e` 中的官方 SHA256 校验通过后再安装。
   - 需要自定义安装盘符/目录时，用 `msiexec /i "<安装包路径>" INSTALL_ROOT="<目标目录>" /passive /norestart` 安装（不要直接剪切已安装文件夹，以免破坏服务与卸载项）。
2. **macOS 端安装**：
   - 优先使用官方 Homebrew 源：`brew tap deskflow/homebrew-tap && brew install deskflow`；无 `brew` 时从 GitHub Releases 下载对应芯片架构（`arm64` / `x86_64`）安装包拖入 `/Applications`。
   - 开源包未购苹果公证签名，若提示“应用已损坏”，执行 `xattr -dr com.apple.quarantine /Applications/Deskflow.app` 清除隔离属性。
3. **跨机 Agent 交接（可选）**：若另一台设备也有 AI Agent，将主控机的局域网 IP、端口 `24800` 与已装版本号整理为一段现成 Prompt，方便用户直接粘贴到另一台设备自动安装并回报客户端 `Screen Name`。

**完成标准**：双端安装校验完成（可执行文件与版本核验无误），版本一致或兼容。

### 3. 首次配对与权限放行（引导用户手动操作）

向用户给出按顺序可点的 4 步配对操作：

1. **被控机（Client）**：选 Client 模式，记下界面顶部的本机屏幕名（区分大小写），填入主控机局域网 IP（默认端口 `24800`）。
2. **主控机（Server）**：选 Server 模式，点击 Configure 打开网格，拖入新屏幕放到对应物理方位（左/右/上/下），双击填入被控机屏幕名保存。
3. **启动与安全认证**：先启动 Server，再启动 Client；首次连接两边核对 TLS 指纹一致后点击信任。
4. **系统权限**：
   - Windows：防火墙放行 `deskflow-core.exe` 入站（覆盖专用/公用网络）。
   - macOS：在「系统设置 → 隐私与安全性 → 辅助功能」勾选 Deskflow，弹出“本地网络”权限时点允许。

**完成标准**：主控机端口 `24800` 与被控机建立 `Established` 连接，光标可跨屏移动。

### 4. 跨平台体验调优（先备份、确认后再改）

1. **定位与备份配置文件**：
   - Windows 主配置：`%APPDATA%\Deskflow\Deskflow.conf`（导出布局在 `C:\ProgramData\Deskflow\deskflow-server.conf`）。
   - macOS 主配置：`~/Library/Deskflow/Deskflow.conf`。
   - 修改前备份原文件，并**先关闭 `deskflow` GUI 进程**（避免运行中的 Qt GUI 退出时覆写磁盘配置）。
2. **macOS 专属修饰键映射（只改 `[computer_<Mac屏幕名>]`，不动 Windows 屏幕）**：
   - Deskflow v1.27+ 的 macOS 客户端中：`super`（及 `meta`）= Command (⌘)，`alt` = Option (⌥)，`ctrl` = Control (⌃)。
   - **方案 A（贴近 Mac 键位位置，默认推荐）**：`modifierAlt=super`、`modifierSuper=alt`、`modifierCtrl=ctrl`（Win 键盘 `Alt→⌘`、`Win→⌥`、`Ctrl→⌃`）。
   - **方案 B（保留 Windows 复制粘贴肌肉记忆）**：`modifierCtrl=super`、`modifierSuper=ctrl`、`modifierAlt=alt`（按 `Ctrl+C/V` 触发 Mac 复制粘贴）。
3. **关闭跨平台键盘语言自动同步**：
   - `languageSync` 是**客户端开关**（默认 `true`），Windows 服务端无关闭项。在 macOS 客户端 `~/Library/Deskflow/Deskflow.conf` 的 `[client]` 段写入 `languageSync=false` 并重启，避免 Windows `zh` 布局触发 Mac 弹窗或输入法串切。
4. **防误触切屏、指针锁定与剪贴板上限（`[server]` 段）**：
   - 切屏延迟：`enableSwitchDelay=true`、`switchDelay=25`（单位 ms；偏爱防误触可设为 `50–150`，追求瞬切可将 `enableSwitchDelay=false`）。
   - 指针锁定：保持 `disableLockToComputer=false`，默认按 `Scroll Lock` 键一键锁定/解锁指针在当前屏；无物理 `Scroll Lock` 键时在 GUI「配置 → 热键」新增 `lockCursorToScreen(toggle)` 绑定。
   - 剪贴板共享：`enableClipboard=true`、`clipboardSize=16`（单位 MB；默认 3 MB 对高清截图偏小，16 MB 兼顾截图与过屏流畅度，过大图片会导致切屏顿挫）。
5. **开机静默常驻与固定 IP 建议**：
   - Windows 后台服务 `Deskflow`（`deskflow-daemon.exe`）默认开机自启，但需由登录后的 GUI 传入用户配置路径；在 `[gui]` 段设 `autoHide=true` 并将 `deskflow.exe` 加入当前用户登录启动项即可实现开机静默收托盘常驻。
   - 休眠恢复优先依赖 v1.27+ 内置保活；仅在实测休眠唤醒频繁死链时开启 `enableHeartbeat=true`。
   - 若主控机为 DHCP 动态获取，提示用户在路由器后台将主控机 MAC 绑定为静态局域网 IP。

**完成标准**：配置写入后启动 GUI 触发 `deskflow-core` 重载，确认核心进程 PID 更新、TCP `24800` 恢复 `Established` 且回读配置文件未被覆写。

### 5. 隐私核查与收尾验收

1. **隐私核查要点**：Deskflow 全程仅在本地局域网内通过 TLS 加密通信，无云端账号与数据上报；唯一外部请求为 `[gui]` 中可选的更新检查（`enableUpdateCheck=true` 访问官方版本接口），追求零外联时可设为 `false`。
2. **交付 4 项用户实测清单**：
   - Mac 端复制粘贴与修饰键映射正常，且 Windows 本机快捷键不受影响。
   - Mac 端中英文输入法切换正常，无异常语言弹窗。
   - 鼠标贴边切屏延迟顺手，`Scroll Lock`（或自定义热键）锁定正常。
   - 跨机双向复制长文本与截图粘贴成功。
