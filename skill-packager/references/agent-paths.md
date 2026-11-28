# 主流 Agent 的 Skill 与配置发现路径速查

编写目标仓库 `README.md` 或调整安装策略时按需查阅。

## 1. Skill 目录对照

| Agent | 全局路径 | 项目级路径 | 关键注意事项 |
| :--- | :--- | :--- | :--- |
| **Antigravity (AGY)** | `~/.gemini/config/skills/<name>/` | `<project>/.agents/skills/<name>/`（也支持 `.agent/`、`_agents/`、`_agent/`） | `~/.gemini/config/` 为全局自动发现根；若装到 `~/.agents/skills`，必须在 `~/.gemini/config/skills.json` 中登记。注意：Gemini CLI 的 `~/.gemini/skills` 与 AGY 不同 |
| **Codex** | `~/.agents/skills/<name>/`（推荐）或 `~/.codex/skills/<name>/` | `<project>/.agents/skills/<name>/` | 强制校验 `SKILL.md` frontmatter（`name` ≤64 字符且为小写连字符，`description` ≤1024 字符） |
| **Claude Code** | `~/.claude/skills/<name>/` | `<project>/.claude/skills/<name>/` | **不自动扫描** `~/.agents/skills` 或 `<project>/.agents/skills`，需直接安装或单独软链到 `.claude/skills` |
| **Cursor** | `~/.cursor/skills/<name>/` | `<project>/.cursor/skills/<name>/`（也扫描 `.agents/skills/`） | 支持原生 Skill 发现 |
| **共享源目录（agents）** | `~/.agents/skills/<name>/` | `<project>/.agents/skills/<name>/` | 适合作为多 Agent 共享目录，但 Claude Code 需另行安装/软链，Antigravity 需在 `skills.json` 中登记 |

## 2. Antigravity `skills.json` 注册示例

若在 Antigravity 中共享 `~/.agents/skills`，将以下条目合并进 `~/.gemini/config/skills.json` 的 `entries`（保留原有条目，官方支持 `~/` 相对家目录写法，每个 entry 仅向下扫描一层）：

```json
{
  "entries": [
    {
      "path": "~/.agents/skills"
    }
  ]
}
```

## 3. 自包含 Skill 原则

- 复制安装（`--mode copy`）只会复制 `skills/<name>/` 单个目录。
- 所有工作流脚本、参考文档与模板都必须放在对应 `skills/<name>/` 内部（`scripts/`、`references/`、`assets/`），禁止用 `../` 指向 Skill 目录外文件。

## 4. Rules、MCP 与 Plugin 打包指引

- **Rules（`rules/`）**：
  - 区分独立 `AGENTS.md`（无 frontmatter，全量加载）与 Antigravity 的 `.agents/rules/*.md`（支持 `trigger` frontmatter，单文件有 24KB 截断上限）。
  - 在 README 中指引用户按需增量合并，切勿覆盖用户已有全局规则。
- **MCP（`mcp/`）**：各客户端配置格式不同，不要混写成一个文件：
  - Antigravity：`mcp_config.json`
  - Claude Code：`.mcp.json`
  - Codex：`~/.codex/config.toml`
  - Cursor：`.cursor/mcp.json`
  - 打包时只提供脱敏示例文件（如 `mcp/agy.mcp_config.example.json`），凭据一律改为环境变量占位符。
- **Plugin 整包（可选）**：
  - 面向 Antigravity 整包分发（含 `skills` + `rules` + `hooks` + `mcp`）时，可按 `plugin` 技能规范在根目录放置 `plugin.json`（注意 `hooks.json` 必须直接位于插件根目录）。
  - 面向 Claude Code 插件市场分发时，可附带 `.claude-plugin/plugin.json`（Antigravity 的 `agy plugin install` 也可导入该格式）。

## 5. `copy` vs `link` 模式选择

- **`copy`（默认，面向他人复用）**：完整复制到目标目录，后续移动或删掉 clone 仓库不影响已安装 Skill。
- **`link`（面向作者多机同步）**：创建指向本地仓库 `skills/<name>` 的符号链接，`git pull` 后立即同步（Windows Git Bash 下 `ln -s` 可能退化为复制，Windows 建议用 WSL、PowerShell 或 `copy` 模式）。
