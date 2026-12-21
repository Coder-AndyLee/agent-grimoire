---
name: code-diff-review
description: >-
  Generate offline annotated code-diff review artifacts (`changes.diff` + single-file dual-mode `changes-review.html`) with built-in 3-tier redaction. 生成代码修改 diff、离线代码审阅页面或讲解式 diff 时使用；支持 Git 分支/提交/工作区对比，以及任意旧/新文件或目录快照对比。
---

# 离线讲解式代码 Diff 审阅生成器

对外分享前检查脱敏范围。脱敏补丁只供审阅，不能直接用于还原原始工程。需要本地重放时，另核原始补丁、基线和应用后的文件内容。

产出单份完全离线自包含的 `changes-review.html`（内置「集中 Diff」与「全量代码 + 导读」双模式切换，采用 SHA-256 CSP 脚本白名单）及标准 `changes.diff` 补丁。

本 Skill 目录本身 **100% 脱敏且可独立发布到 GitHub**；内网域名、链接模板和自定义脱敏词典均通过本机外部 profile 在运行期注入，严禁写入 Skill 目录。

## 步骤

### 1. 确定对比基线、范围与脱敏档位
1. **Git 仓库**：显式传入 `--git-base <BASE_REF>`（例如上一版可核实的 release tag / 线上分支）到 `--git-head WORKTREE`（自动包含已提交、暂存、未暂存与未跟踪文件）；CLI 缺省 `--git-base HEAD` 仅看未提交改动，涉及跨提交交付时务必显式指定基线。支持从仓库任意子目录或新 `git init` 空仓运行，且不解引用软链接。
2. **非 Git 快照**：使用 `--left <旧路径> --right <新路径>`（单文件或目录）或 `--pairs <pairs.json>`（异名文件映射清单）。
3. **脱敏档位**（`--redact`）：
   - `secrets`（默认）：自动打码高危密钥（含 JSON/YAML/`.env`/Bearer/JWT/PEM/URI 密码）及本机用户主目录路径。
   - `strict`（外发/跨团队分享）：全覆盖脱敏源码正文、路径、Git 分支/仓库元信息、`.diff` 头部和 `annotations.json` 讲解，剥离外链，只保留脱敏后哈希；可选追加 `--diff-only` 裁剪未改源码。
   - `none`（仅内部可信环境）：保留原始源码，仅对疑似密钥输出告警。
4. **本地私有配置注入**（可选）：按 `--profile <path>` > 环境变量 `CODE_DIFF_REVIEW_PROFILE` > `~/.config/code-diff-review/profile.json` 加载（传 `--no-auto-profile` 禁用自动发现与环境变量）。自动发现的 profile **仅加载 `redaction` 规则**；`titlePrefix`/`docUrl`/`linkTemplates` 仅在显式 `--profile` 或命中 `repoMatch` 时注入，防止私有配置污染无关公开项目。格式见 [local-profile.example.json](examples/local-profile.example.json)。
- **完成标准**：明确本次对比的左右版本/路径、输出目录和 `--redact` 档位。

### 2. 提取快照、生成补丁与讲解骨架
调用 `scripts/build_review.py extract`（纯 Python 3.9+ 标准库，零外部依赖）：

```bash
# Git 仓库模式（务必按基线传 --git-base）
python3 <SKILL_DIR>/scripts/build_review.py extract \
  --repo <REPO_DIR> --git-base <BASE_REF> --git-head WORKTREE \
  --redact secrets --out <OUT_DIR>

# 双目录 / 单文件对比模式
python3 <SKILL_DIR>/scripts/build_review.py extract \
  --left <OLD_PATH> --right <NEW_PATH> \
  --redact secrets --out <OUT_DIR>
```

产物包含：`<OUT_DIR>/changes.diff`、`<OUT_DIR>/review-data.json`、`<OUT_DIR>/annotations.skeleton.json`。
- **完成标准**：退出码为 0，三份产物已落盘且终端确认脱敏档位与命中统计。

### 3. 编写高信噪比中文讲解（可选，纯看 Diff 可跳过）
1. 读取 `<OUT_DIR>/annotations.skeleton.json`，字段与写作规范见 [annotations-schema.md](references/annotations-schema.md)。
2. 写入 `<OUT_DIR>/annotations.json`：顶层写明 `title`、`verificationStatus`、`baselineNote` 与 `summary`；逐文件写一句话 `goal` 与精确 `hunkId` 说明（删除项用 `notes` 锚定 `side: "left"`；大文件可补充 `chapters`）。
3. 严禁把讲解混入源码或 `changes.diff`；`render` 阶段会自动按当前脱敏策略对讲解二次脱敏。
- **完成标准**：关键文件与 Hunk 均有准确锚定讲解，数字与验证状态有实测依据。

### 4. 渲染离线 HTML 并执行强校验
```bash
# 带讲解渲染（若跳过第 3 步，省略 --annotations 参数即可）
python3 <SKILL_DIR>/scripts/build_review.py render \
  --data <OUT_DIR>/review-data.json \
  --annotations <OUT_DIR>/annotations.json \
  --out <OUT_DIR>/changes-review.html

# 强校验（strict 外发时建议传入同一 --profile 或 --forbid 复核）
python3 <SKILL_DIR>/scripts/build_review.py verify \
  --html <OUT_DIR>/changes-review.html \
  --diff <OUT_DIR>/changes.diff
```

- **完成标准**：`render` 与 `verify` 均返回 0（SHA-256 CSP 白名单、脱敏残余重扫、锚点边界与补丁格式校验全过），向用户交付 `changes-review.html`、`changes.diff` 路径及验证摘要。

## 打包或公开分享本 Skill 前自检
发布到 GitHub 前运行：
```bash
python3 <SKILL_DIR>/scripts/build_review.py audit-package
```
全目录全文扫描（含多行私钥、高危文件名、内网 IP 与非示例 URL），必须返回 `AUDIT PASS`。
