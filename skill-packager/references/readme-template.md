# README 模板（合集仓单包 README 与独立单仓 README）

使用说明：
1. 将所有 `{{...}}` 替换为真实内容，不得残留任何 `{{...}}`。
2. 删除不适用的可选段落（如无 `rules/` 或 `mcp/` 时删除对应段落）。
3. 合集仓中每个 `<item-name>/README.md` 使用「模板 1」；独立单仓根目录使用「模板 2」。

---

## 模板 1：合集仓子目录专属 `<item-name>/README.md`

```markdown
# {{ITEM_NAME}}

> {{ONE_LINE_SUMMARY}}

[← 返回仓库总目录](../README.md)

## 适用场景

{{USE_CASES}}

## 前置条件

{{PREREQUISITES}}

---

## Clone 后如何生效

先克隆所属合集仓库到本地：

```bash
git clone {{GIT_CLONE_URL}}
cd {{REPO_DIR_NAME}}
```

### 方式 A：直接让你的 Agent 帮你安装（推荐）

在克隆后的仓库根目录打开你的 Agent（Antigravity、Codex、Claude Code、Cursor 等），直接复制发送：

> 请阅读 `{{ITEM_NAME}}/README.md`，识别你当前所属的 Agent 类型，先用 `bash scripts/install.sh --target <对应目标> --skill {{ITEM_NAME}} --dry-run` 预览安装计划并向我确认目标路径（不要覆盖我已有的同名自定义配置）；我确认后再执行安装，并验证 `{{ITEM_NAME}}` 已生效。

**不想安装、只想临时试用？** 直接发送：

> 请阅读 `{{ITEM_NAME}}/SKILL.md` 并按其中的步骤帮我完成：你的具体任务描述。

### 方式 B：命令行单独安装本项

```bash
# 1. 先预览（不改文件）
bash scripts/install.sh --target agy --skill {{ITEM_NAME}} --dry-run

# 2. 按你使用的 Agent 执行安装（支持 agy / agents / codex / claude / cursor / project / claude-project / all）
bash scripts/install.sh --target agy --skill {{ITEM_NAME}}
# Claude Code: bash scripts/install.sh --target claude --skill {{ITEM_NAME}}
# Codex:       bash scripts/install.sh --target agents --skill {{ITEM_NAME}}
# Cursor:      bash scripts/install.sh --target cursor --skill {{ITEM_NAME}}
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
cp -RL ./{{ITEM_NAME}} ~/.gemini/config/skills/{{ITEM_NAME}}
```

```powershell
# Windows PowerShell
New-Item -ItemType Directory -Force "$HOME\.agents\skills" | Out-Null
Copy-Item -Recurse -Force ".\{{ITEM_NAME}}" "$HOME\.agents\skills\{{ITEM_NAME}}"
```

</details>

{{OPTIONAL_RULES_OR_MCP_SECTION}}

---

## 验证是否生效

新开一轮 Agent 对话，任选一种方式验收：
1. 输入 `/{{ITEM_NAME}}`（或直接点名 `{{ITEM_NAME}}`）。
2. 发送：`请检查你当前可用的 skills 列表，确认 {{ITEM_NAME}} 是否已加载，并简述它的触发条件。`

## 使用示例

{{USAGE_EXAMPLES}}

## 更新与卸载

- **更新**：`git pull` 后，若为 `copy` 模式重跑 `bash scripts/install.sh --target <目标> --skill {{ITEM_NAME}} --force`；`link` 模式拉取即生效。
- **卸载**：`bash scripts/install.sh --target <目标> --skill {{ITEM_NAME}} --uninstall`
```

---

## 模板 2：独立单仓根目录 `README.md`

```markdown
# {{REPO_NAME}}

> {{ONE_LINE_SUMMARY}}

## 包含内容

| 名称 | 类型 | 作用 | 典型触发场景 |
| :--- | :--- | :--- | :--- |
{{SKILL_TABLE_ROWS}}

## 前置条件

{{PREREQUISITES}}

---

## 快速开始：Clone 后如何生效

```bash
git clone {{GIT_CLONE_URL}}
cd {{REPO_DIR_NAME}}
```

### 方式 A：直接让你的 Agent 帮你安装（推荐）

在仓库目录内打开你的 Agent，直接发送：

> 请阅读当前目录的 `README.md`，识别你当前所属的 Agent 类型，先用 `bash scripts/install.sh --target <对应目标> --dry-run` 预览安装计划并向我确认目标路径（不要覆盖我已有的同名自定义配置）；我确认后再执行安装，并验证 `{{PRIMARY_SKILL_NAME}}` 已生效。

### 方式 B：命令行一键安装

```bash
bash scripts/install.sh --target agy --dry-run
bash scripts/install.sh --target agy          # Antigravity 全局
bash scripts/install.sh --target claude       # Claude Code 全局
bash scripts/install.sh --target agents       # Codex / 共享目录
bash scripts/install.sh --target cursor       # Cursor 全局
bash scripts/install.sh --target all          # 自动探测本机已有 Agent
```

- 软链同步追加 `--mode link`；覆盖更新追加 `--force`（非本仓目录会自动备份为 `.bak-<时间戳>`）。
- 单项目生效：`--target project --project-dir /path/to/your-project`（Claude Code 用 `--target claude-project`）。

#### 各 Agent 安装路径速查

| `--target` | 目标路径 | 适用 Agent |
| :--- | :--- | :--- |
| `agy` | `~/.gemini/config/skills` | Antigravity 全局（自动发现） |
| `agents` | `~/.agents/skills` | Codex 全局 / 共享目录（AGY 需在 `skills.json` 登记 `"path": "~/.agents/skills"`） |
| `codex` | `~/.codex/skills` | Codex 本地目录 |
| `claude` | `~/.claude/skills` | Claude Code 全局 |
| `cursor` | `~/.cursor/skills` | Cursor 全局 |
| `project` | `<project>/.agents/skills` | AGY / Codex / Cursor 单项目 |
| `claude-project` | `<project>/.claude/skills` | Claude Code 单项目 |

{{OPTIONAL_RULES_OR_MCP_SECTION}}

---

## 验证、使用示例与卸载

- **验证**：新开对话输入 `/{{PRIMARY_SKILL_NAME}}`，或让 Agent 检查可用 skills 列表确认 `{{PRIMARY_SKILL_NAME}}` 已加载。
- **示例**：
{{USAGE_EXAMPLES}}
- **安全卸载**：`bash scripts/install.sh --target <安装时的目标> --uninstall`

## License

{{LICENSE_INFO}}
```
