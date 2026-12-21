# Agent Grimoire

> **个人与开源共享的 AI Agent 魔导书** —— 每个一级文件夹都是一卷独立的 Skill 或自动化工作流，内含专属说明、执行指令与配套脚本，Clone 后即可在 Antigravity、Codex、Claude Code、Cursor 等 Agent 上即插即用。

---

## 已收录咒语（Skills & Workflows）

<!-- CATALOG:START -->
| 名称 | 说明 | 入口文档 |
| :--- | :--- | :--- |
| `chrome-agent-cdp` | **官方 Chrome 独立分身直连（CDP）**<br>• 针对内置 `browser` 高频截屏耗时与缺少非抢占式 Computer Use 的轻量临时替代方案<br>• 复用官方 Chrome 独立档案（仅 `127.0.0.1:9222`），0 npm 依赖，37 字索引免常驻插件税<br>• 支持精简正文、AX 控件树与同源只读 JSON 接口直拉，秒级读取无 CLI 重型网页后台 | [README](./chrome-agent-cdp/README.md) · [SKILL](./chrome-agent-cdp/SKILL.md) |
| `code-diff-review` | **离线讲解式代码 Diff 审阅生成器**<br>• 单文件双模式离线 HTML（集中 Diff 双/单栏 + 全量代码与逻辑导读）与标准 `changes.diff`<br>• 支持 Git 工作区/分支及任意双目录对比，含词元级高亮、Python AST 视图与行级批注导出<br>• 内置三档隐私脱敏（`none`/`secrets`/`strict`）与外部本地 Profile 运行期注入 | [README](./code-diff-review/README.md) · [SKILL](./code-diff-review/SKILL.md) |
| `lan-kvm-clipboard` | **跨设备键鼠共享与剪贴板同步指南（Deskflow + Hammerspoon）**<br>• 附 5 分钟高可读手动配置速查与脱敏模板（双端 TLS 配对、权限放行与常见排障）<br>• 覆盖 macOS 专属修饰键映射、关闭语言同步、切屏延迟、剪贴板上限与纯剪贴板（CrossPaste）防冲突<br>• 配套开源 Hammerspoon 脱敏脚本，解决 Mac 客户端无法用 Mac Mouse Fix 的痛点，实现侧键切桌面与中键调度中心 | [README](./lan-kvm-clipboard/README.md) · [SKILL](./lan-kvm-clipboard/SKILL.md) |
| `music-studio` | **AI 辅助音乐创作与多轨制作工作流**<br>• 支持原创歌词、哼唱、纯配乐与已有 MIDI 四类入口，同音色响度对齐盲听选曲<br>• Antigravity 主控协同 Codex（可选独立作曲/无损校验/复核），旋律锁定事件零差异可回退<br>• 工作流走 GitHub、私人作品与大文件走 Google Drive，无缝衔接 Mac Logic Pro 终制 | [README](./music-studio/README.md) · [SKILL](./music-studio/SKILL.md) |
| `netease-playlist` | **网易云个性化推歌与自动建单**<br>• 多风格独立偏好记忆（全局共性 + 分场景分桶）<br>• 扫码授权，精准搜歌过滤翻唱/伴奏并建隐私歌单<br>• 回读红心收藏与删歌行为，自动校准听歌品味 | [README](./netease-playlist/README.md) · [SKILL](./netease-playlist/SKILL.md) |
| `skill-packager` | **跨 Agent Skill 打包与发布工具**<br>• 自动同步至默认合集仓或新建独立 GitHub 仓库<br>• 个人/公司隐私零容忍双层审核 + 多端沙箱安装验收<br>• 自动生成含 Clone 生效指南的 README 与目录索引 | [README](./skill-packager/README.md) · [SKILL](./skill-packager/SKILL.md) |
| `vlog-auto-edit` | **本地旅行 Vlog 全自动剪辑流水线**<br>• 支持手机/运动相机混拍筛选与横竖屏画幅切换<br>• 看片后按画面情绪智能推荐配乐，支持秒级补挂与无 BGM 母带导出<br>• 自动生成去 AI 味旁白、配音与字幕，审片微调后导出 4K 成片 | [README](./vlog-auto-edit/README.md) · [SKILL](./vlog-auto-edit/SKILL.md) |
<!-- CATALOG:END -->

> 点进任意目录即可查看该 Skill / 工作流的独立 `README.md`、前置依赖与使用示例。

---

## 快速开始：Clone 后如何生效

先将仓库克隆到本地并进入目录：

```bash
git clone https://github.com/Coder-AndyLee/agent-grimoire.git
cd agent-grimoire
```

> 也可通过 GitHub 页面 **Download ZIP** 下载解压；下文统一使用 `bash scripts/install.sh`，不依赖文件执行权限位。

### 方式 A：直接让你的 Agent 帮你安装（推荐，最省心）

在克隆后的 `agent-grimoire` 目录内打开你的 Agent（Antigravity、Codex、Claude Code、Cursor 等），直接复制发送：

> 请阅读当前目录的 `README.md`，识别你当前所属的 Agent 类型；先执行 `bash scripts/install.sh --list` 查看收录的 skills，并用 `bash scripts/install.sh --target <对应目标> --dry-run` 预览安装计划让我确认目标路径（不要覆盖我已有的同名自定义配置）；我确认后再执行安装并验证是否生效。

如果只想安装其中某一个技能（例如 `<skill-name>`），在对话里指名只装它即可（或在下方命令加 `--skill <skill-name>`）。

**不想全局安装、只想临时试用？** 直接发给 Agent：

> 请阅读当前目录下的 `<skill-name>/SKILL.md` 并按照其中的步骤帮我完成：你的具体任务描述。

### 方式 B：命令行一键安装

`scripts/install.sh` 支持全仓安装或通过 `--skill` 按需单选安装，内置归属校验（防误删）与覆盖自动备份。

```bash
# 0. 查看当前仓库已收录的 Skill / 工作流列表
bash scripts/install.sh --list

# 1. 预览安装计划（不改动任何文件）
bash scripts/install.sh --target agy --dry-run

# 2. 按你使用的 Agent 安装全部（或加 --skill <name1,name2> 仅安装指定项）
bash scripts/install.sh --target agy          # Antigravity 全局（~/.gemini/config/skills）
bash scripts/install.sh --target agents       # Codex 全局 / 多 Agent 共享目录（~/.agents/skills）
bash scripts/install.sh --target codex        # Codex 本地目录（~/.codex/skills）
bash scripts/install.sh --target claude       # Claude Code 全局（~/.claude/skills）
bash scripts/install.sh --target cursor       # Cursor 全局（~/.cursor/skills）
bash scripts/install.sh --target all          # 自动探测本机已安装的全局 Agent 并逐一安装

# 3. 仅对单个项目生效
bash scripts/install.sh --target project --project-dir /path/to/your-project         # AGY / Codex / Cursor
bash scripts/install.sh --target claude-project --project-dir /path/to/your-project  # Claude Code
```

- **软链模式（推荐用于 `git pull` 自动同步更新）**：在命令末尾追加 `--mode link`（软链模式下请勿删除或移动本地 `agent-grimoire` 目录）。
- **覆盖更新**：追加 `--force`（若目标处已有你自己编写的同名目录，脚本会先自动备份为 `.bak-<时间戳>`）。
- **可选社区 CLI**：`npx skills add Coder-AndyLee/agent-grimoire`

#### 各 Agent 安装路径速查

| `--target` | 目标路径 | 适用 Agent |
| :--- | :--- | :--- |
| `agy` | `~/.gemini/config/skills` | Antigravity 全局（自动发现） |
| `agents` | `~/.agents/skills` | Codex 全局 / 多 Agent 共享目录（AGY 需在 `~/.gemini/config/skills.json` 登记 `"path": "~/.agents/skills"`） |
| `codex` | `~/.codex/skills` | Codex 本地技能目录 |
| `claude` | `~/.claude/skills` | Claude Code 全局 |
| `cursor` | `~/.cursor/skills` | Cursor 全局 |
| `project` | `<project>/.agents/skills` | Antigravity / Codex / Cursor 单项目 |
| `claude-project` | `<project>/.claude/skills` | Claude Code 单项目 |

<details>
<summary>手动安装命令（macOS / Linux / Windows PowerShell）</summary>

**macOS / Linux**：
```bash
# 以单独安装某个目录为例（按需替换为 ~/.gemini/config/skills、~/.claude/skills 等）
mkdir -p ~/.agents/skills
cp -RL ./<skill-name> ~/.agents/skills/<skill-name>
```

**Windows (PowerShell)**（Windows 也可使用 WSL / Git Bash，或直接采用方式 A）：
```powershell
New-Item -ItemType Directory -Force "$HOME\.agents\skills" | Out-Null
Copy-Item -Recurse -Force ".\<skill-name>" "$HOME\.agents\skills\<skill-name>"
```

</details>

---

## 验证是否生效

新开一轮 Agent 对话，任选以下方式确认：

1. 直接输入 `/<skill-name>`（或在对话中点名该 Skill）。
2. 发送：`请列出你当前已加载的可用 skills，确认目标技能是否在列表中并简述其触发条件。`

## 更新与安全卸载

- **更新**：
  - `link` 模式：在仓库目录执行 `git pull` 即可同步生效。
  - `copy` 模式：先 `git pull`，再运行 `bash scripts/install.sh --target <安装时的目标> --force`。
- **安全卸载**（仅卸载由本仓库安装的软链或带来源标记的目录，不会误删你原有的同名自定义技能）：
  ```bash
  # 卸载全部（或追加 --skill <name> 仅卸载某一项）
  bash scripts/install.sh --target <安装时的目标> --uninstall
  ```

## License

MIT License — 详见 [LICENSE](./LICENSE)。

## 离线回归

在独立、未存放个人数据的副本中运行。先准备 Python 3.12、Node.js 20 和 Bash。测试使用临时安装目录，不要求浏览器登录或音乐平台账号。

```bash
python -m pytest -p no:cacheprovider -q scripts/tests code-diff-review/tests music-studio/scripts/tests
python -B skill-packager/scripts/audit_bundle.py . --skip-git --no-local-config
```

正式音乐渲染需在本机配置 `MUSIC_STUDIO_SF2` 指向已授权的 SoundFont 文件。第一条需要 pytest、mido、PyYAML、numpy、scipy、soundfile、pyloudnorm、requests、cryptography、qrcode 和 Pillow。建议设置 `PYTHONDONTWRITEBYTECODE=1` 后运行，避免生成缓存。第二条只检视副本内容，不能代替发布前的 Git 历史与本机规则审核。真实登录、设备配对、音色库试听和四种安装目录的宿主发现行为需另行验证。

详见[维护与跨端验收](docs/maintenance.md)。
