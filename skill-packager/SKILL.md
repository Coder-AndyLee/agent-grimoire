---
name: skill-packager
description: 将本地 Skill 或项目工作流打包发布到 GitHub 跨 Agent 复用仓库（支持合入个人默认合集仓自动识别更新/新建，也支持另建独立新仓库），执行脱敏体检并生成含 Clone 后生效指南的 README。当用户要求打包、发布、更新或开源 Skill / 工作流到 GitHub 时使用。
---

# Skill 与工作流 GitHub 打包发布

## 执行步骤

### 1. 选择投放模式、核查授权与依赖闭包

1. 读取本机配置 `~/.config/skill-packager/config.json`（含个人身份 `profile` 与默认合集仓 `default_repo`），按用户意图进入对应分支：
   - **模式 A：合集仓同步（默认）** —— 用户未要求单建新仓且已配置 `default_repo` 时使用：
     - 校验 `default_repo.local_path` 工作区状态；干净且有远端时执行 `git -C <local_path> pull --ff-only`。
     - 运行 [scripts/sync_catalog.py](scripts/sync_catalog.py) 检测目标 `<item-name>` 状态：
       ```bash
       python3 <本技能目录>/scripts/sync_catalog.py check <local_path> <item-name>
       ```
       - 返回 `EXISTS` → **更新模式**（增量更新已有目录并保留专属结构）。
       - 返回 `NEW` → **新建模式**（新建一级目录并登记到根索引表）。
   - **模式 B：新建独立仓库（不复用默认合集仓）** —— 当用户明确要求单独建仓、不放入默认合集仓，或本机尚未配置 `default_repo` 时使用：
     - 继承 `profile` 中的个人 `owner`、`git_user_name`、`git_user_email`、`deny_regexes` 与默认父目录（严禁使用全局公司邮箱）。
     - **必问可见性**：只要用户本轮未明确指定，**必须主动询问**新建仓库设为 `public`（公开）还是 `private`（私有），禁止静默套用默认值；确认的可见性同步决定第 4 步体检严格度（`public` 传 `--public`）。
     - 同时向用户确认其他未指定的项：新仓库名（未提供时给出 2~3 个候选名）、本地输出目录（默认 `<default_parent_dir>/<new-repo>`）、布局（单主题包默认 `nested` 即 `skills/<name>/`，若是新建另一个合集仓则用 `flat`）及协议（公开仓默认 MIT）。
     - 新建独立仓库不会修改或覆盖 `default_repo`（除非用户主动要求切换默认合集仓）。
2. **来源授权与依赖闭包核查**：
   - 确认每项待打包资产归属（自写 / 第三方含开源协议 / 内部受限）；公司内部或禁止外发资产不得进入公开仓库。
   - 扫描源 `SKILL.md` 与脚本引用的其他 Skill、外部 CLI 和环境变量，明确是一起打包还是写入前置条件。

**完成标准**：已明确投放模式（合集仓 `NEW`/`EXISTS` 或独立新仓）、源清单、授权合规性、依赖闭包与输出目录。

### 2. 组装自包含目录、解耦环境并同步安装脚本

1. **目录结构规范**（所有工作流必须自包含在对应 Skill 目录内，禁止 `../` 引用目录外文件）：
   - **合集仓（`flat` 布局）**：
     ```text
     <repo-root>/
     ├── README.md                 # 总览（含 <!-- CATALOG:START/END --> 自动索引表）
     ├── .gitignore
     ├── scripts/install.sh        # 支持全仓或 --skill <name> 单项安装
     └── <item-name>/              # 每个一级文件夹对应一个 Skill 或工作流
         ├── README.md             # 必填：该项专属说明与 Clone 后生效指南
         ├── SKILL.md              # 必填：合规 frontmatter + 执行步骤
         └── scripts/ references/ assets/ rules/ mcp/ examples/  # 按需
     ```
   - **独立单仓（`nested` 布局）**：
     ```text
     <new-repo-root>/
     ├── README.md                 # 必填：单仓总览与 Clone 后生效指南
     ├── .gitignore
     ├── LICENSE                   # 按需
     ├── scripts/install.sh        # 从本技能 assets/install.sh 复制并 chmod +x
     ├── skills/
     │   └── <item-name>/          # 必填：自包含 Skill 目录（含 SKILL.md）
     └── rules/ mcp/ examples/     # 可选
     ```
2. **解引用同步**：
   - 新建目录或独立新仓：用 `rsync -aL`（或 `cp -RL`）展开软链复制，排除 `.git`、`.venv`、`node_modules`、`__pycache__`、`.DS_Store`、日志与本地缓存；若源对象无 `SKILL.md`，补写合规 frontmatter（`name` 小写连字符 ≤64 字符，`description` ≤1024 字符）。
   - 合集仓更新模式：以本地源文件为准同步（`rsync -aL --delete --exclude='README.md'` 保留专属 `README.md` 后再按最新变更刷新其内容，清理已删旧文件）。
3. **路径与凭据解耦**：替换本机绝对路径、私人邮箱、内网域名/IP 与真实凭据为相对路径、`~`、环境变量或 `.env.example`。改动脚本后重跑语法或冒烟检查。
4. 复制 [assets/install.sh](assets/install.sh) 到目标仓库 `scripts/install.sh` 并 `chmod +x`；按 [references/agent-paths.md](references/agent-paths.md) 核对各客户端路径。独立新仓需补充 `.gitignore`（及协议 `LICENSE`）。

**完成标准**：目标目录均为实体文件（无软链），脚本解耦后冒烟通过，无缓存垃圾。

### 3. 生成/更新 `README.md`（及合集仓索引）

1. 按 [references/readme-template.md](references/readme-template.md) 编写 `README.md`（合集仓用模板 1 写 `<item-name>/README.md`；独立单仓用模板 2 写根目录 `README.md`），删除模板指引与不适用章节。
2. 若为 `flat` 合集仓，刷新根目录总索引表：
   ```bash
   python3 <本技能目录>/scripts/sync_catalog.py update-readme <repo_root>
   ```

**完成标准**：全文无任何 `{{...}}` 占位符，包含内嵌多 Agent 路径表、Clone 后对话/命令行/Windows 生效指南及验证卸载命令；合集仓根索引表与实际目录一致。

### 4. 自动化脱敏体检与沙箱实装验收

1. 运行 [scripts/audit_bundle.py](scripts/audit_bundle.py)：
   - 公开仓追加 `--public`；合集仓更新单包时可追加 `--item <item-name>`。
   - 合并 `profile.deny_regexes` 及源文件中出现的非公开主机名作为 `--deny-regex` 传入：
   ```bash
   python3 <本技能目录>/scripts/audit_bundle.py <repo_root> [--public] [--item <item-name>] [--deny-regex '<正则>']
   ```
   所有阻断项必须清零，逐项确认告警项。
2. **沙箱实装与卸载验收**（合集仓追加 `--skill <item-name>`，独立单仓可直接全量实装）：
   ```bash
   bash <repo_root>/scripts/install.sh --target agy [--skill <item-name>] --dry-run
   TMP_HOME="$(mktemp -d)"
   HOME="${TMP_HOME}" bash <repo_root>/scripts/install.sh --target agy,claude,codex,cursor [--skill <item-name>] --mode copy
   HOME="${TMP_HOME}" bash <repo_root>/scripts/install.sh --target agy,claude,codex,cursor [--skill <item-name>] --uninstall
   rm -rf "${TMP_HOME}"
   ```

**完成标准**：`audit_bundle.py` 返回退出码 `0`，沙箱实装与卸载均通过且无残留。

### 5. Git 身份门禁、差异汇报与发布授权

1. **硬性身份门禁**：
   - 若为独立新仓且未初始化 Git，执行 `git -C <repo_root> init -b main` 并立即写入局部身份：`git -C <repo_root> config --local user.name "<git_user_name>"` 与 `user.email "<git_user_email>"`。
   - 核对 `git -C <repo_root> config --local user.name` / `user.email` 必须等于 `profile` 中的个人 GitHub 身份，**严禁落回全局公司邮箱**；推送前核对 `gh auth status` 当前账号与目标 `owner` 一致。
2. 执行 `git -C <repo_root> status --short` 与 `git -C <repo_root> diff --stat`，向用户汇报投放模式（合集仓新建 / 合集仓更新 / 独立新仓）、目录路径、变更清单、体检结论与沙箱实装结果。
3. **提交、建仓与推送门禁**：
   - 当 `push_policy` 为 `confirm_diff`（默认）或新建独立仓库时：**先暂停等待用户明确确认仓库名、可见性与变更内容**，获批后再执行：
     - 已有远端合集仓：`git add` → `git commit` → `git push`
     - 独立新仓：`git add` → `git commit` → `gh repo create <owner>/<new-repo> --<public|private> --source=<repo_root> --remote=origin --push`
   - 仅当合集仓配置了 `auto_push` 且本次明确允许自动上传时，才在体检 0 阻断后直接提交推送。

**完成标准**：交付报告基于实测输出；未经授权不建仓、不提交、不推送，严禁使用公司邮箱提交。
