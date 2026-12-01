# skill-packager

> 将本地 Skill 或项目工作流打包发布到 GitHub 跨 Agent 复用仓库：支持合入个人默认合集仓（自动识别已存在更新 / 不存在新建并维护总目录），也支持另建独立新仓库，内置**上传前完全脱敏终审**（机器全量扫描、默认 Git 历史提交与身份核验、外部域名/非文本清单提取）及跨 Agent 生效指南生成。

[← 返回仓库总目录](../README.md)

## 适用场景

- 把本地整理好的 Agent Skill（Antigravity / Codex / Claude Code / Cursor）或项目工作流脚本整理成干净、完全脱敏、可复用的 GitHub 仓库。
- 上传前强制执行完全脱敏终审：自动拦截个人/公司隐私、密钥/JWT/通用 Webhook/URL 凭据、本机路径、路径名敏感词与待推送 Git 历史残留，检测 `.ipynb` 未清空输出，并汇总外部域名与非文本文件清单辅助人工终审。
- 持续维护个人 Skill 合集仓：每次调用自动判断目标目录是否已存在，存在则增量更新，不存在则新建目录并刷新根索引表。
- 需要临时把某个主题工作流单独发布为独立 GitHub 仓库（自动询问 `public` 或 `private`，不污染默认合集仓）。

## 前置条件

- 运行环境：macOS / Linux（Windows 可通过 WSL、Git Bash 或 PowerShell 手动复制）
- 基础依赖：`python3`（标准库，无第三方包）、`bash`、`git`、`rsync`（可选，无则用 `cp -RL`）
- 可选依赖：GitHub CLI（`gh`，用于直接建仓与推送）
- 可选本机配置：如需绑定个人默认合集仓与独立 Git 身份，可参考 [examples/config.example.json](examples/config.example.json) 在本机创建 `~/.config/skill-packager/config.json`（该文件位于本机用户目录，不会被打包上传）。

---

## Clone 后如何生效

先克隆合集仓库到本地：

```bash
git clone https://github.com/Coder-AndyLee/agent-grimoire.git
cd agent-grimoire
```

### 方式 A：直接让你的 Agent 帮你安装（推荐）

在克隆后的 `agent-grimoire` 根目录打开你的 Agent（Antigravity、Codex、Claude Code、Cursor 等），直接复制发送：

> 请阅读 `skill-packager/README.md`，识别你当前所属的 Agent 类型，先用 `bash scripts/install.sh --target <对应目标> --skill skill-packager --dry-run` 预览安装计划并向我确认目标路径（不要覆盖我已有的同名自定义配置）；我确认后再执行安装，并验证 `skill-packager` 已生效。

**不想安装、只想临时试用？** 直接发送：

> 请阅读 `skill-packager/SKILL.md` 并按其中的步骤帮我把本地的 `<目标 Skill 或工作流>` 打包整理成可上传 GitHub 的仓库。

### 方式 B：命令行单独安装本项

```bash
# 1. 先预览（不改文件）
bash scripts/install.sh --target agy --skill skill-packager --dry-run

# 2. 按你使用的 Agent 执行安装（支持 agy / agents / codex / claude / cursor / project / claude-project / all）
bash scripts/install.sh --target agy --skill skill-packager
# Claude Code: bash scripts/install.sh --target claude --skill skill-packager
# Codex:       bash scripts/install.sh --target agents --skill skill-packager
# Cursor:      bash scripts/install.sh --target cursor --skill skill-packager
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
cp -RL ./skill-packager ~/.gemini/config/skills/skill-packager
```

```powershell
# Windows PowerShell
New-Item -ItemType Directory -Force "$HOME\.agents\skills" | Out-Null
Copy-Item -Recurse -Force ".\skill-packager" "$HOME\.agents\skills\skill-packager"
```

</details>

---

## 验证是否生效

新开一轮 Agent 对话，任选一种方式验收：
1. 输入 `/skill-packager`（或在对话中直接点名 `skill-packager`）。
2. 发送：`请检查你当前可用的 skills 列表，确认 skill-packager 是否已加载，并简述它的触发条件。`

## 使用示例

- **同步到个人默认合集仓（自动新建或更新）**：
  > 用 `skill-packager` 把我的 `my-workflow` 打包并更新到默认 GitHub 仓库。
- **另建一个独立仓库发布**：
  > 用 `skill-packager` 把当前项目的自动化工作流单独新建一个 GitHub 仓库发布。

## 更新与卸载

- **更新**：`git pull` 后，若为 `copy` 模式重跑 `bash scripts/install.sh --target <目标> --skill skill-packager --force`；`link` 模式拉取即生效。
- **卸载**：`bash scripts/install.sh --target <目标> --skill skill-packager --uninstall`
