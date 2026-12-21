---
name: skill-packager
description: 打包发布或更新本地 Skill / 工作流到 GitHub 复用仓库（含上传前完全脱敏终审与 README）。
disable-model-invocation: true
---

# Skill 与工作流 GitHub 打包发布

预览时如发现目标有无归属标记的同名目录或来源不同的软链，先保护原件，核对来源并确认替换范围。不要自动加 `--force`。

> **红线约束（不可跳过）**：严禁上传任何**个人隐私**（真实姓名/拼音、邮箱、手机号、证件号、本机绝对路径、私有配置）与**公司敏感信息**（公司/团队名、内网域名/IP、私有文档链接、内部账号/工具/业务数据、密钥/Token/Cookie）。**每次提交与推送前必须完成第 5 步「上传前完全脱敏终审」**，任一阻断项或残留未清零一律中止上传。

## 执行步骤

### 1. 选择投放模式、核查授权与依赖闭包

1. 读取本机配置 `~/.config/skill-packager/config.json`（含个人身份 `profile` 与默认合集仓 `default_repo`；该配置文件仅留存本机，严禁进入任何仓库），按用户意图进入分支：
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
     - **必问可见性**：只要用户本轮未明确指定，**必须主动询问**新建仓库设为 `public`（公开）还是 `private`（私有），禁止静默套用默认值。
     - 同时向用户确认其他未指定的项：新仓库名（未提供时给出 2~3 个候选名）、本地输出目录（默认 `<default_parent_dir>/<new-repo>`）、布局（单主题包默认 `nested` 即 `skills/<name>/`，若是新建另一个合集仓则用 `flat`）及协议（公开仓默认 MIT）。
     - 新建独立仓库不会修改或覆盖 `default_repo`（除非用户主动要求切换默认合集仓）。
2. **来源授权与隐私初筛**：
   - 确认每项待打包资产归属（自写 / 第三方含开源协议 / 公司内部受限）；公司内部资产或含业务机密的脚本严禁打包上传。
   - 扫描源 `SKILL.md` 与脚本引用的其他 Skill、外部 CLI 和环境变量，明确是一起打包还是写入前置条件。

**完成标准**：已明确投放模式、源清单、授权合规性、依赖闭包、可见性与输出目录。

### 2. 组装自包含目录、脱敏解耦并同步安装脚本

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
   - 合集仓更新时先核对指定源码、打包副本和上次发布版本。用 `rsync -aLni --exclude=README.md` 预览，双方修改同一文件时先保留两版并列出冲突。只同步已确认的文件。删除、覆盖冲突或回写源目录需分别核对授权。
3. **彻底脱敏与路径解耦**：清除或替换所有个人隐私、公司名称/内部链接/内网 IP、本机绝对路径与真实凭据为相对路径、`~`、环境变量或 `.env.example`。改动脚本后重跑语法或冒烟检查。
4. 复制 [assets/install.sh](assets/install.sh) 到目标仓库 `scripts/install.sh` 并 `chmod +x`；按 [references/agent-paths.md](references/agent-paths.md) 核对各客户端路径。独立新仓需补充 `.gitignore`（及协议 `LICENSE`）。

**完成标准**：目标目录均为纯实体脱敏文件（无软链、无个人/公司信息），脚本解耦后冒烟通过。

### 3. 生成/更新 `README.md`（及合集仓索引）

1. 按 [references/readme-template.md](references/readme-template.md) 编写 `README.md`（合集仓用模板 1 写 `<item-name>/README.md`；独立单仓用模板 2 写根目录 `README.md`），删除模板指引与不适用章节。
2. 若为 `flat` 合集仓，刷新根目录总索引表。含 `<br>` 的手写多行介绍会保留，内容变更时人工核对这些行。
   ```bash
   python3 <本技能目录>/scripts/sync_catalog.py update-readme <repo_root>
   ```

**完成标准**：全文无任何 `{{...}}` 占位符，包含内嵌多 Agent 路径表、Clone 后对话/命令行/Windows 生效指南及验证卸载命令；合集仓根索引表与实际目录一致。

### 4. 沙箱实装与卸载验收

在定稿文件的基础上验证安装与卸载脚本可正常执行且无残留（合集仓追加 `--skill <item-name>`，独立单仓全量实装）：

```bash
bash <repo_root>/scripts/install.sh --target agy [--skill <item-name>] --dry-run
TMP_HOME="$(mktemp -d)"
HOME="${TMP_HOME}" bash <repo_root>/scripts/install.sh --target agy,claude,codex,cursor [--skill <item-name>] --mode copy
HOME="${TMP_HOME}" bash <repo_root>/scripts/install.sh --target agy,claude,codex,cursor [--skill <item-name>] --uninstall
rm -rf "${TMP_HOME}"
```

**完成标准**：沙箱实装与卸载全部通过且无残留；若在此阶段修改了脚本或文档，进入下一步重新终审。

### 5. 上传前完全脱敏终审（强制门禁）

所有文件内容与 README 定稿后、执行 `git commit` / `git push` 或 `gh repo create` 之前，**必须执行以下两步终审**（私有仓库同样执行，不得跳过）：

1. **机器全量脱敏扫描（确定性规则已固化到脚本）**
   ```bash
   python3 <本技能目录>/scripts/audit_bundle.py <repo_root> --public [--item <item-name>] [--deny-regex '<额外特征>']
   ```
   - 目标含 `.git` 时默认自动开启局部身份核验与待推送历史提交（`author`/`committer`、`commit message`、`diff` 新增行及 `remote URL`）扫描，并自动加载本机 `config.json` `deny_regexes` 及 OS/Git 特征。
   - **阻断项必须为 `0`**；若告警提示未配置自定义 `deny_regexes` 或存在未清空的 `.ipynb` 输出，先按需补充 `--deny-regex` 或清理输出后重跑。
2. **人工补位终审（聚焦机器扫不到的 3 项）**
   审阅 `git -C <repo_root> status --short`、`git -C <repo_root> diff` 及全部新增文件，逐项确认：
   - **语境敏感信息**：无未入屏蔽词的公司/团队名、内部项目代号、内部专属 CLI/平台名、真实业务数据或中文姓名/花名；
   - **外部域名清单**：逐条核验脚本输出的全部外部域名均为公开合法站点（发现私有文档或内网域名立即脱敏）；
   - **非文本文件与历史残留**：逐条核验脚本列出的图片/PDF/压缩包等不含内部界面或敏感元数据；若待推送历史命中敏感残留，须重写清理历史后再推，禁止仅用新 commit 覆盖。
   - 发现任何残留先修复，再重跑脚本直至 `0 阻断` 且上述 3 项全部清零。

**完成标准**：`audit_bundle.py` 返回退出码 `0`（0 阻断），外部域名清单、非文本文件清单与语境敏感项均逐项核验清零。

### 6. Git 身份门禁、审核回执与发布授权

1. **硬性身份门禁**：
   - 若为独立新仓且未初始化 Git，执行 `git -C <repo_root> init -b main` 并立即写入局部个人身份：`git -C <repo_root> config --local user.name "<git_user_name>"` 与 `user.email "<git_user_email>"`。
   - 核对 `git -C <repo_root> config --local user.name` / `user.email` 与 `profile` 一致且**绝不使用全局公司邮箱**；核对 `gh auth status` 当前登录账号与目标 `owner` 一致。
2. 向用户出具**「上传前审核回执」**，必须包含：
   - 投放模式（合集仓新建 / 更新 / 独立新仓）、目录路径与变更文件清单；
   - **完全脱敏终审结论**：机器扫描退出码与生效规则数（0 阻断）、待推送历史提交扫描条数与结果、外部域名清单核验结论、非文本文件核验结论及语境敏感项复核结论；
   - 沙箱实装结果与 Git 提交身份。
3. **提交、建仓与推送门禁**：
   - 每次提交与推送前须按 `push_policy`（默认 `confirm_diff`）或新建独立仓库规则**暂停等待用户明确确认**，获批后再执行：
     - 已有远端合集仓：`git add` → `git commit` → 复检 `git log -1 --format='%ae'` 非公司邮箱并重跑 `audit_bundle.py` → `git push`
     - 独立新仓：`git add` → `git commit` → 复检提交邮箱并重跑 `audit_bundle.py` → `gh repo create <owner>/<new-repo> --<public|private> --source=<repo_root> --remote=origin --push`

**完成标准**：审核回执基于真实命令输出；严禁跳过完全脱敏终审、严禁使用公司邮箱提交、未经授权不推送远端。
