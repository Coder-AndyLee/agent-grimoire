# chrome-agent-cdp

直连本机官方 Chrome 独立分身（CDP）的零依赖轻量 Agent Skill，用于高速读取无专用 CLI 的网页平台与重型管理后台（如监控看板、配置平台、SPA 后台）。

---

## 特殊说明：为什么需要这个临时替代方案

本技能并非要发明新的浏览器自动化框架，而是面向以下两个现实痛点的**轻量临时替代方案**：

1. **弥补 Antigravity 内置 `browser` 的效率短板**
   - 内置 `browser` 采用“主控 → 轻模型子代理 → 反复截屏看图试探”的间接链路，在重型单页管理后台（SPA）、监控图表与代码编辑器页面中，容易出现单轮耗时数分钟、反复读截图、看图认数偏差等问题。
   - 本技能让主控直接通过本机调试通道（CDP）读取精简正文、无障碍控件树（AXTree）或借登录态直拉同源只读 JSON，将多分钟的截屏试探压缩到秒级。
2. **作为缺少原生 Computer Use（或不便抢占主屏幕）时的平替**
   - 当当前 Agent 宿主尚未提供流畅的原生 Computer Use，或不想让 Computer Use 占用主鼠标与日常办公浏览器时，本方案通过官方 Chrome 独立分身提供“后台独立窗口 + 可随时人工接力登录/确认”的折中体验。
3. **兼顾零常驻上下文税与办公合规**
   - **不装重型浏览器 MCP 插件**：避免每轮对话白交上千字的 MCP 工具与技能常驻描述税（本技能 `SKILL.md` 索引仅 37 字符）。
   - **不引入闭源第三方浏览器**：直接复用本机已安装的官方 Google Chrome，并以独立 `--user-data-dir` 与主浏览器物理隔离，仅监听本机回环地址 `127.0.0.1`。

> **退场说明**：若后续宿主内置浏览器支持主控低延迟结构化直连，或提供稳定、非抢占式（支持后台隔离窗口）的原生 Computer Use，本技能可直接平滑退役。

---

## 目录结构

```text
chrome-agent-cdp/
├── SKILL.md                  # Agent 触发索引与只读执行规范（极简省流）
├── README.md                 # 本说明文档
└── scripts/
    ├── start-chrome.sh       # 一键启动官方 Chrome 独立分身（macOS LaunchServices 托管）
    ├── cdp                   # Node 20 包装入口（零 npm 依赖）
    └── cdp.mjs               # CDP 直连核心脚本（status/tabs/open/text/ax/fetch/eval/close）
```

---

## 环境要求

- **操作系统**：macOS（已安装官方 `/Applications/Google Chrome.app`）
- **运行时**：Node.js 20+（内置 `fetch` 与 `--experimental-websocket`，无需 `npm install`）

---

## 快速上手

1. **可选：创建全局快捷命令**
   ```bash
   chmod +x ~/.agents/skills/chrome-agent-cdp/scripts/start-chrome.sh ~/.agents/skills/chrome-agent-cdp/scripts/cdp
   ln -sf ~/.agents/skills/chrome-agent-cdp/scripts/start-chrome.sh ~/.local/bin/chrome-agent
   ```
2. **启动官方 Chrome 分身并登录目标站点**
   ```bash
   chrome-agent
   ```
   首次启动会弹出一个全新的干净 Chrome 窗口（独立目录 `~/.chrome-agent-profile`，不触碰主 Chrome 数据）。在分身窗口内完成一次目标站点登录，随后最小化或放副屏即可。
3. **验证连接**
   ```bash
   ~/.agents/skills/chrome-agent-cdp/scripts/cdp status
   ~/.agents/skills/chrome-agent-cdp/scripts/cdp tabs
   ```
4. **常用只读命令**
   ```bash
   # 查看全部命令与参数
   ~/.agents/skills/chrome-agent-cdp/scripts/cdp help

   # 读取标签页精简文本
   ~/.agents/skills/chrome-agent-cdp/scripts/cdp text 0

   # 提取交互控件清单（替代截屏找按钮）
   ~/.agents/skills/chrome-agent-cdp/scripts/cdp ax 0 --filter "Save"

   # 借已登录标签页同源 Cookie 直接拉取只读 JSON 并落盘
   ~/.agents/skills/chrome-agent-cdp/scripts/cdp fetch 0 "/api/example" --out /tmp/out.json
   ```

---

## 安全与使用边界

- **本地回环隔离**：调试端口默认仅绑定 `127.0.0.1:9222`（可通过 `CHROME_AGENT_PORT` 覆盖），不向局域网暴露。
- **档案隔离**：独立使用 `~/.chrome-agent-profile`（可通过 `CHROME_AGENT_PROFILE` 覆盖），不读取主 Chrome 的密码、书签与会话。
- **默认只读**：`SKILL.md` 约束 Agent 默认仅执行只读查询；涉及保存、提交、修改、删除或发布等写操作必须先征得用户明确授权。
- **适用边界**：已有专用 CLI 的平台优先走 CLI；纯视觉排版检查或一次性公开轻浏览直接使用内置浏览器即可。
