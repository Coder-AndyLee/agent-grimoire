# music-studio

> 广义 AI 辅助音乐创作与多轨制作工作流：创作者专注歌词灵感与审美决策，由 Antigravity 主控协同 Codex（可选独立作曲/高约束校验/复核）、本地 Python MIDI 工具链与 Logic Pro，完成从盲听选曲、无损旋律锁定改轨、多端云盘同步到成品交付的完整闭环。

[← 返回仓库总目录](../README.md)

## 适用场景

- 零编曲基础的作词人，希望只提供 4～8 句原创歌词与大白话听感反馈，即可完成旋律候选盲听、局部只改伴奏不改旋律与整曲多轨编曲。
- 广义音乐创作起步：支持原创歌词出歌、哼唱/清唱转 MIDI、纯音乐/视频配乐与已有 MIDI 局部改轨四种入口，提供 Fast（快速样片）/ Studio（默认多轨）/ Pro（精细制作）三种模式。
- 同时使用 **Google AI Ultra（Antigravity）** 与 **ChatGPT Plus（Codex）**，并结合 **Mac 上 Logic Pro** 进行最终真实音源渲染与混音的个人音乐工作室。
- 需要跨设备无缝接续、公私数据严格隔离（工作流代码走 GitHub，私人作品与大文件走 Google Drive 离线镜像模式）的创作者。

### 核心架构与制作闭环

```text
                       创作者（作词 / 试听 / 定稿）
                                 │
                        日常只面对这一个窗口
                                 ▼
                  ┌─────────────────────────────┐
                  │   主控窗口（Antigravity）     │
                  │  收词 · 管状态 · 合并唯一正式版 │
                  └──────────────┬──────────────┘
                                 │  单页交接单（引用 locks.yaml）
           ┌─────────────────────┼─────────────────────┐
           ▼                     ▼                     ▼
  ┌─────────────────┐   ┌─────────────────┐   ┌─────────────────┐
  │ 主控日常执行层   │   │ 跨家族协作者     │   │ 本地 Python 脚本 │
  │ 常规作曲与改轨   │   │ （Codex · 按需） │   │ FluidSynth渲染  │
  │ 轻量审阅与同步   │   │ 独立作曲/攻坚/复核│   │ 无损校验/LUFS对齐│
  └────────┬────────┘   └────────┬────────┘   └────────┬────────┘
           └─────────────────────┼─────────────────────┘
                                 ▼
                独立私人作品库（Google Drive · MusicStudio/）
                      STATUS · DECISIONS · NEXT 三件套
                                 │
                 ┌───────────────┴───────────────┐
                 ▼                               ▼
      Flow Music / Lyria               Mac 上的 Logic Pro
    （单独分组试听带人声样片）          （挂真实音源 / 录唱 / 混音母带）
```

详细规范、七阶段制作闭环、双通道同步避坑与 M1～M9 里程碑见 [references/design-spec.md](./references/design-spec.md)；**MacBook 一站式环境配置、音色库清单与 Codex 开发开工指南**见 [references/env-setup.md](./references/env-setup.md)；脚本编写分工见 [scripts/README.md](./scripts/README.md)；历史选型论证与公开参考见 [references/codex-context.md](./references/codex-context.md)。

## 前置条件

- **首轮最小硬依赖（M1～M3，推荐直接在 MacBook 一次配齐）**：
  - Python 3.10+ 独立虚拟环境（`mido`、`numpy`、`scipy`、`soundfile`、`pyloudnorm`、`pyyaml`、`pytest`；校验器禁用 `pretty_midi`）；
  - **FluidSynth + 免费 GM SoundFont**（如 `GeneralUser GS` 或 `FluidR3_GM`，本机缓存不入库；纯 Python 合成仅用于单测）及 **FFmpeg**。
- **按需扩展依赖（M4～M8）**：
  - 本地 `codex` CLI / App（脚本开发期主力编写 A/B/C，M4 跨端独立作曲与复核）；
  - Google Drive 桌面同步客户端（设为离线可用/镜像模式，通过环境变量 `MUSIC_STUDIO_HOME` 指向私人作品库）；
  - Mac 上的 **Logic Pro**（免费官方声音资源库 Studio Piano / Bass / Strings / Drum Kit Designer）及可选人声工具（Flow Music / Lyria、Synthesizer V）。
- **隐私与目录分离约定**：私人歌词、录音、未发行音频与审美档案仅保存在 `$MUSIC_STUDIO_HOME`，绝不放进本仓库目录。

---

## Clone 后如何生效

先克隆所属合集仓库到本地：

```bash
git clone https://github.com/Coder-AndyLee/agent-grimoire.git
cd agent-grimoire
```

### 方式 A：直接让你的 Agent 帮你安装（推荐）

在克隆后的仓库根目录打开你的 Agent（Antigravity、Codex、Claude Code、Cursor 等），直接复制发送：

> 请阅读 `music-studio/README.md`，识别你当前所属的 Agent 类型，先用 `bash scripts/install.sh --target <对应目标> --skill music-studio --dry-run` 预览安装计划并向我确认目标路径（不要覆盖我已有的同名自定义配置）；我确认后再执行安装，并验证 `music-studio` 已生效。

**不想安装、只想临时试用？** 直接发送：

> 请阅读 `music-studio/SKILL.md` 和 `music-studio/references/design-spec.md`，先核对当前机器和项目实际状态，再接续我的音乐创作工作流。

### 方式 B：命令行单独安装本项

```bash
# 1. 先预览（不改文件）
bash scripts/install.sh --target agents --skill music-studio --dry-run

# 2. 按你使用的 Agent 执行安装（支持 agy / agents / codex / claude / cursor / project / claude-project / all）
bash scripts/install.sh --target agents --skill music-studio
# Antigravity: bash scripts/install.sh --target agy --skill music-studio
# Claude Code: bash scripts/install.sh --target claude --skill music-studio
# Cursor:      bash scripts/install.sh --target cursor --skill music-studio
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
mkdir -p ~/.agents/skills
cp -RL ./music-studio ~/.agents/skills/music-studio
```

```powershell
# Windows PowerShell
New-Item -ItemType Directory -Force "$HOME\.agents\skills" | Out-Null
Copy-Item -Recurse -Force ".\music-studio" "$HOME\.agents\skills\music-studio"
```

</details>

---

## 验证是否生效

新开一轮 Agent 对话，任选一种方式验收：
1. 输入 `/music-studio`（或直接点名 `music-studio`）。
2. 发送：`请检查你当前可用的 skills 列表，确认 music-studio 是否已加载，并简述它的触发条件。`

## 使用示例

```text
请启动 /music-studio，先核对当前机器环境和 MUSIC_STUDIO_HOME 状态；
如果已有歌曲，先读 STATUS.md、DECISIONS.md、NEXT.md 再告诉我下一步；
如果尚未开工，先用 4 句测试词跑通 M2~M3 最小闭环（两版短副歌盲听 -> 锁定主旋律 -> 只改伴奏不改旋律并做无损校验）。
```

## 更新与卸载

- **更新**：`git pull` 后，若为 `copy` 模式重跑 `bash scripts/install.sh --target <目标> --skill music-studio --force`；`link` 模式拉取即生效。
- **卸载**：`bash scripts/install.sh --target <目标> --skill music-studio --uninstall`

本地渲染先配置授权音色库 `MUSIC_STUDIO_SF2`。为每次校验和试听指定新的报告及 WAV 文件名，详见[脚本约束](scripts/README.md)。
