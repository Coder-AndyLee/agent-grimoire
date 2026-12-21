# vlog-auto-edit

> 面向 Apple Silicon Mac 的本地旅行 Vlog 自动剪辑流水线：把手机 + 运动相机混拍素材放进单文件夹，通过本地固化脚本完成入库初筛、看片后按画面情绪智能推荐配乐与节拍分析、横竖屏重构图（纸感画册 / 暗房框 / 安全裁切）、本地 MLX 本人声音克隆配音、采样级零错字 ASS 字幕、720p 交互审片页与 4K 成片 / DaVinci Resolve FCPXML 导出。

[← 返回仓库总目录](../README.md)

## 适用场景

- 手机（如小米 / iPhone）竖屏照片、HDR 视频与运动相机（如 DJI Pocket）横屏视频混拍，想快速整理并剪成一条克制有质感的旅行 Vlog。
- 既需要 **16:9 横屏主画布优雅兼容竖屏**（纸感画册卡 + 低饱和暗房框，拒绝廉价高斯模糊），也支持按需一键切换 **纯横屏（16:9）** 或 **纯竖屏（9:16）**。
- 希望全程在本地运行：无外部视频剪辑云服务依赖，自带本地 MLX 声音克隆（`Qwen3-TTS`）与离线三轨母带混音，并导出 `timeline.fcpxml` 供 DaVinci Resolve 精修。

## 前置条件

- **系统与硬件**：Apple Silicon macOS（M 系列芯片，建议 ≥16GB 内存；依赖 VideoToolbox 硬件编码、MoltenVK GPU `libplacebo`、Apple Vision 与 MLX）。
- **运行时目录与环境变量**：
  - `VLOG_HOME`（可选，默认 `~/vlog-studio`）：用于存放隔离的 `.tools/` 工具链、`.venv/` Python 环境、开源字体、TTS 缓存、LUT、BGM 与每次出行的 `projects/`（与 Skill 代码目录分离，后续更新 Skill 不会覆盖你的素材与环境）。
  - `scripts/env.sh` 在激活时会自动导出 `VLOG_SKILL_DIR`、`VK_ICD_FILENAMES` 与 `MVK_CONFIG_LOG_LEVEL`。
- **一键初始化本地依赖（零 `sudo`、免 Homebrew）**：安装 Skill 后执行一次初始化脚本即可自动配置 `uv`、Python 3.12 `.venv`、隔离版 `ffmpeg`/`moltenvk`/`exiftool` 与霞鹜文楷开源字体：
  ```bash
  # 可选：先 export VLOG_HOME=~/my-vlog-studio 自定义运行目录
  bash <SKILL_DIR>/scripts/setup_env.sh
  ```
- **可选用户资产**（放入 `$VLOG_HOME` 对应目录）：
  - `$VLOG_HOME/luts/`：调色 `.cube` LUT（如日系 NC 胶片 LUT、DJI `D-Log M -> Rec.709` 官方 LUT），在 `styles/japanese-nc-essay.yaml` 中配置路径。
  - `$VLOG_HOME/bgm/`：常用免版权 BGM 音频文件。
  - 本人 **10~20 秒安静干声**（任意 `.m4a/.wav/.mp3`）：首次启用 `qwen3-clone` 本地声音克隆时会自动从 Hugging Face 下载 `Qwen3-TTS-12Hz-1.7B-Base-8bit`（约 1.9GB）与 `whisper-small-mlx`（约 500MB）。

---

## Clone 后如何生效

先克隆所属合集仓库到本地：

```bash
git clone https://github.com/Coder-AndyLee/agent-grimoire.git
cd agent-grimoire
```

### 方式 A：直接让你的 Agent 帮你安装（推荐）

在克隆后的仓库根目录打开你的 Agent（Antigravity、Codex、Claude Code、Cursor 等），直接复制发送：

> 请阅读 `vlog-auto-edit/README.md`，识别你当前所属的 Agent 类型，先用 `bash scripts/install.sh --target <对应目标> --skill vlog-auto-edit --dry-run` 预览安装计划并向我确认目标路径（不要覆盖我已有的同名自定义配置）；我确认后再执行安装，并验证 `vlog-auto-edit` 已生效。

**不想安装、只想临时试用？** 直接发送：

> 请阅读 `vlog-auto-edit/SKILL.md` 并按其中的步骤帮我把 `<素材目录路径>` 里的旅行照片和视频自动剪成一条 Vlog。

### 方式 B：命令行单独安装本项

```bash
# 1. 先预览（不改文件）
bash scripts/install.sh --target agy --skill vlog-auto-edit --dry-run

# 2. 按你使用的 Agent 执行安装（支持 agy / agents / codex / claude / cursor / project / claude-project / all）
bash scripts/install.sh --target agy --skill vlog-auto-edit
# Claude Code: bash scripts/install.sh --target claude --skill vlog-auto-edit
# Codex:       bash scripts/install.sh --target agents --skill vlog-auto-edit
# Cursor:      bash scripts/install.sh --target cursor --skill vlog-auto-edit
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
cp -RL ./vlog-auto-edit ~/.gemini/config/skills/vlog-auto-edit
```

```powershell
# Windows PowerShell（本流水线运行依赖 Apple Silicon macOS，Windows 仅支持复制查看文档）
New-Item -ItemType Directory -Force "$HOME\.agents\skills" | Out-Null
Copy-Item -Recurse -Force ".\vlog-auto-edit" "$HOME\.agents\skills\vlog-auto-edit"
```

</details>

---

## 验证是否生效

新开一轮 Agent 对话，任选一种方式验收：
1. 输入 `/vlog-auto-edit`（或直接点名 `vlog-auto-edit`）。
2. 发送：`请检查你当前可用的 skills 列表，确认 vlog-auto-edit 是否已加载，并简述它的触发条件。`

也可在终端执行本地脚本自检（需先完成 `setup_env.sh` 初始化）：

```bash
source ~/.gemini/config/skills/vlog-auto-edit/scripts/env.sh
python ~/.gemini/config/skills/vlog-auto-edit/scripts/smoke_e2e.py
```

## 使用示例

- **日常一键剪旅行 Vlog（默认 16:9 横屏兼容竖屏）**：
  > 用 `vlog-auto-edit` 把 `/path/to/kyoto-trip` 里的照片和视频剪成一条 1 分钟左右的日系散文旅行 Vlog，城市写“京都”，Pocket 开了机内 NC。
- **看完片后再按画面情绪选配乐并秒级补挂**：
  > 先别指定 BGM，看完素材后按画面氛围帮我推荐 3~5 首适合有旁白的配乐；我放好本地音频后再挂上去踩点排片。
  ```bash
  source <SKILL_DIR>/scripts/env.sh
  python <SKILL_DIR>/scripts/run_pipeline.py analyze-bgm \
    --project "$VLOG_HOME/projects/kyoto-trip" --bgm /path/to/bgm.m4a
  ```
- **导出终版同时留一份无 BGM 母带（便于在抖音/小红书叠加平台正版曲库）**：
  ```bash
  source <SKILL_DIR>/scripts/env.sh
  python <SKILL_DIR>/scripts/run_pipeline.py final \
    --project "$VLOG_HOME/projects/kyoto-trip" --export-no-bgm
  ```
- **按需切换纯竖屏画幅发短视频**：
  > 基于刚才的项目重新导出 `pure_portrait` 竖屏版（1080×1920），旁白用我的参考干声 `/path/to/my-voice.m4a` 克隆配音。
- **单独试听本地克隆声音**：
  ```bash
  source <SKILL_DIR>/scripts/env.sh
  python <SKILL_DIR>/scripts/voice_tool.py --mode qwen3-clone \
    --ref-audio /path/to/my-voice.m4a --text "刚出车站就起风了，海边的空气咸咸的。"
  ```

## 更新与卸载

- **更新**：`git pull` 后，若为 `copy` 模式重跑 `bash scripts/install.sh --target <目标> --skill vlog-auto-edit --force`；`link` 模式拉取即生效（不会覆盖 `$VLOG_HOME` 里的运行环境、素材与项目）。
- **卸载**：`bash scripts/install.sh --target <目标> --skill vlog-auto-edit --uninstall`

## 配乐预检

独立操作 `analyze-bgm` 的 `--bgm` 与 `--clear` 互斥。绑定时应选本地音频文件，不能传目录。已有配乐时先保留项目配置，处理后核对节拍分析结果。首次合成配音可能加载模型，离线回归先确认缓存完整。

独立 `analyze-bgm --bgm` 会在音频分析成功后才保存绑定。若写配置时中断，请对照 `trip.yaml` 和 `bgm_analysis.json` 的路径再继续。
