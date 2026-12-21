# code-diff-review

> 离线讲解式代码 Diff 审阅生成器：一键将 Git 改动或任意旧/新目录快照生成标准 `changes.diff` 与单文件双模式离线审阅页 `changes-review.html`（内置三档隐私脱敏与本地配置注入）。

[← 返回仓库总目录](../README.md)

## 适用场景

- **代码改动交付与离线 Review**：把 Git 分支/标签/提交/工作区（含已提交、暂存、未暂存与未跟踪文件）生成可转发、双击即开的离线交互审阅页，无需启动服务或联网。
- **非 Git 快照对比**：支持任意旧/新单文件、双目录或自定义映射清单（`--pairs`）对比（如数据平台 SQL/Python 导出脚本）。
- **双模式阅读与高精度 Diff**：单份 HTML 内置「集中 Diff（双栏 / 单栏 Unified）」与「全量代码 + 逻辑导读」一键切换；支持多语言词法高亮、UTF-16 词元级行内高亮、Python AST 逻辑视图与函数级校验、局部上下文展开、跨文件搜索、行级/块级批注及 Markdown/JSON 导出。
- **可安全外发的隐私脱敏**：Skill 本体 100% 脱敏且支持外部本地 profile 运行期注入；产物提供 `none` / `secrets`（默认）/ `strict`（含 `--diff-only`）三档脱敏，并采用 SHA-256 CSP 脚本白名单。

## 前置条件

- **Python 3.9+**（仅使用标准库，无需 `pip install` 任何第三方依赖）。
- **Git**（仅在使用 Git 仓库采集模式时需要）。
- （可选）如需注入私有链接模板、内部域名或自定义敏感词典，可参考 `examples/local-profile.example.json` 在仓库外创建 `~/.config/code-diff-review/profile.json`。

---

## Clone 后如何生效

先克隆所属合集仓库到本地：

```bash
git clone https://github.com/Coder-AndyLee/agent-grimoire.git
cd agent-grimoire
```

### 方式 A：直接让你的 Agent 帮你安装（推荐）

在克隆后的仓库根目录打开你的 Agent（Antigravity、Codex、Claude Code、Cursor 等），直接复制发送：

> 请阅读 `code-diff-review/README.md`，识别你当前所属的 Agent 类型，先用 `bash scripts/install.sh --target <对应目标> --skill code-diff-review --dry-run` 预览安装计划并向我确认目标路径（不要覆盖我已有的同名自定义配置）；我确认后再执行安装，并验证 `code-diff-review` 已生效。

**不想安装、只想临时试用？** 直接发送：

> 请阅读 `code-diff-review/SKILL.md` 并按其中的步骤帮我完成：为当前仓库相对 `main` 分支的代码改动生成离线讲解式 Diff 审阅页。

### 方式 B：命令行单独安装本项

```bash
# 1. 先预览（不改文件）
bash scripts/install.sh --target agy --skill code-diff-review --dry-run

# 2. 按你使用的 Agent 执行安装（支持 agy / agents / codex / claude / cursor / project / claude-project / all）
bash scripts/install.sh --target agy --skill code-diff-review
# Claude Code: bash scripts/install.sh --target claude --skill code-diff-review
# Codex:       bash scripts/install.sh --target agents --skill code-diff-review
# Cursor:      bash scripts/install.sh --target cursor --skill code-diff-review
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
cp -RL ./code-diff-review ~/.gemini/config/skills/code-diff-review
```

```powershell
# Windows PowerShell
New-Item -ItemType Directory -Force "$HOME\.agents\skills" | Out-Null
Copy-Item -Recurse -Force ".\code-diff-review" "$HOME\.agents\skills\code-diff-review"
```

</details>

---

## 本地私有配置注入（可选）

为保持 Skill 本体可安全公开分发，私有域名、内部链接模板和团队专属脱敏词典均保存在 Skill 目录之外：

1. 将 `examples/local-profile.example.json` 复制到 `~/.config/code-diff-review/profile.json`（或任意外部路径并通过 `--profile <path>` / `CODE_DIFF_REVIEW_PROFILE` 指定）。
2. 自动发现的 profile 默认仅加载 `redaction` 防护词典（防止私有标题/链接误注入无关公开项目）；仅在显式 `--profile` 或命中 `repoMatch` 时启用外链与标题前缀。
3. 外发审阅时使用 `--redact strict`（可选 `--diff-only`），源码正文、路径、Git 分支/仓库元信息、`.diff` 头部和 `annotations.json` 讲解将全链路一致性假名脱敏，并自动剥离外链。

---

## 验证是否生效

新开一轮 Agent 对话，任选一种方式验收：
1. 输入 `/code-diff-review`（或直接说“用 `code-diff-review` 生成本次代码修改的 diff 审阅页”）。
2. 发送：`请检查你当前可用的 skills 列表，确认 code-diff-review 是否已加载，并简述它的触发条件。`

## 使用示例

```bash
# 1. Git 仓库对比（release tag / 主分支 -> 当前工作区含未跟踪文件）
python3 code-diff-review/scripts/build_review.py extract \
  --repo /path/to/repo --git-base main --git-head WORKTREE \
  --redact secrets --out ./review-out

# 2. 双目录快照对比（开启 strict 全链路脱敏）
python3 code-diff-review/scripts/build_review.py extract \
  --left ./snapshot_v1 --right ./snapshot_v2 \
  --redact strict --out ./review-out

# 3. 渲染离线审阅页（可选附加 --annotations ./review-out/annotations.json）并执行强校验
python3 code-diff-review/scripts/build_review.py render \
  --data ./review-out/review-data.json \
  --out ./review-out/changes-review.html

python3 code-diff-review/scripts/build_review.py verify \
  --html ./review-out/changes-review.html \
  --diff ./review-out/changes.diff

# 4. 运行自带单测与发包前脱敏自检
python3 code-diff-review/tests/test_code_diff_review.py -v
python3 code-diff-review/scripts/build_review.py audit-package
```

## 更新与卸载

- **更新**：`git pull` 后，若为 `copy` 模式重跑 `bash scripts/install.sh --target <目标> --skill code-diff-review --force`；`link` 模式拉取即生效。
- **卸载**：`bash scripts/install.sh --target <目标> --skill code-diff-review --uninstall`

## 验收边界

目录快照的审阅页适合核对变更范围。准备应用补丁时，先在同一基线的独立副本中执行 `git apply --check changes.diff`，再实际应用并比较目标文件内容和模式。脱敏可能改变文字，脱敏版本仅用于阅读。
