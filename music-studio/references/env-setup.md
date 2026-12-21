# 环境配置、音色库清单与 Codex 开发开工指南

> **推荐路线**：若最终宿主软件是 **Mac 上的 Logic Pro**，**强烈建议直接在 MacBook 上一步到位完成环境配置、脚本开发、本地测试与 Logic Pro 导入验收**（Homebrew 一行装工具、Google Drive 一次配齐、生成完 MIDI 顺手拖进 Logic Pro 验证，免去 Windows/Mac 两套环境反复迁移）。下文同时提供 Windows PC 备选方案。

---

## 1. MacBook 一站式环境配置（推荐主路径）

### 1.1 系统工具（Homebrew，约 2 分钟）

```bash
brew install fluidsynth ffmpeg git
```

验证安装：

```bash
fluidsynth --version
ffmpeg -version
python3 --version   # 建议 3.10+
```

### 1.2 独立 Python 虚拟环境（不要建在技能目录内）

为防止虚拟环境文件被打包或误同步进 Git 仓库，请把 `.venv` 放在独立的本机路径（如 `~/venvs/music-studio`）：

```bash
mkdir -p ~/venvs
python3 -m venv ~/venvs/music-studio
source ~/venvs/music-studio/bin/activate
python -m pip install --upgrade pip
pip install mido numpy scipy soundfile pyloudnorm pyyaml pytest
```

> **重要避坑**：**不要给旋律锁定校验器安装或引入 `pretty_midi`**。`pretty_midi` 内部会将 MIDI 事件转为浮点秒，极易引入微小舍入误差导致误报或漏报；校验器只用 `mido` 直接读取原始整数 tick。

### 1.3 免费通用音色库（GM SoundFont，M1 试听硬依赖）

FluidSynth 需要一份 `.sf2` 通用音色库，才能把多轨 MIDI 渲染成正常的钢琴、贝斯、弦乐和鼓声（纯 Python 合成音色仅限单元测试使用，不得用于人耳盲听定旋律）。

* **推荐二选一**（均免费）：
  1. **GeneralUser GS**（约 30 MB，轻巧均衡，推荐起步）
  2. **FluidR3_GM**（约 140 MB，经典通用）
* **存放原则**：**纯本机缓存，既不传 GitHub，也不传 Google Drive**。建议存放在 `~/SoundFonts/`（如 `~/SoundFonts/GeneralUser_GS.sf2`），并在 `~/.zshrc` 中登记环境变量：

```bash
# ~/.zshrc
export MUSIC_STUDIO_HOME="$HOME/Library/CloudStorage/GoogleDrive-<你的账号目录>/My Drive/MusicStudio"
export MUSIC_STUDIO_SF2="$HOME/SoundFonts/GeneralUser_GS.sf2"
```

> **过渡技巧**：若尚未挂载 Google Drive，可先把 `MUSIC_STUDIO_HOME` 临时指向本机测试目录（如 `$HOME/MusicStudioSandbox`），等脚本跑通后再改为云盘目录，无需改一行代码。

### 1.4 Logic Pro 资源库与同步防坑（M5 精修准备）

1. **官方自带音源（免费，前期无需买任何付费插件）**：
   打开 Logic Pro → 菜单栏 `Logic Pro → 声音资源库 → 打开声音资源库管理器`，确保至少勾选下载：
   - **Studio Piano**（钢琴）
   - **Studio Bass**（贝斯）
   - **Studio Strings**（弦乐）
   - **Drum Kit Designer**（套鼓，挂接第 10 通道鼓轨）
2. **Google Drive 桌面端设置**：
   将 `MusicStudio` 文件夹设为**离线可用 / 镜像模式（Mirror / Available Offline）**，避免流式占位符触发读写失败或产生 `*(1)*` 冲突副本。
3. **`.logicx` 工程防损坏**：
   始终在 Mac 本地非同步目录（如 `~/Music/LogicActive/`）打开并编辑 `.logicx` 工程；收工时在 Logic Pro 中整合素材并**彻底关闭 Logic**，再打包成 `.zip` 放入 Google Drive 的 `songs/<song-id>/logic/` 备份。

### 1.5 拉取仓库与启用技能

```bash
git clone https://github.com/Coder-AndyLee/agent-grimoire.git ~/Projects/agent-grimoire
cd ~/Projects/agent-grimoire

# 预览并安装到多 Agent 共享真源目录（~/.agents/skills/music-studio）
bash scripts/install.sh --target agents --skill music-studio --dry-run
bash scripts/install.sh --target agents --skill music-studio
```

> **唯一真源约定**：后续在 MacBook 上用 Codex 编写脚本时，统一编辑 `~/.agents/skills/music-studio/`；开发并验收完成后，再用 `skill-packager` 单向同步回 `agent-grimoire/music-studio/` 并推送 GitHub，严禁双边直接互改造成漂移。

---

## 2. Windows PC 备选配置（仅当在 PC 跑本地测试时参考）

* **Python 虚拟环境**：建在技能目录之外（如 `D:\venvs\music-studio`），安装同上 7 个包：`mido numpy scipy soundfile pyloudnorm pyyaml pytest`。
* **FluidSynth 与 FFmpeg**：从官方 Releases 下载解压至 `D:\FluidSynth\` 与 `D:\FFmpeg\`，把各自的 `bin` 目录加入系统 `PATH`。
* **免费音色库**：下载 `.sf2` 放至 `D:\SoundFonts\`，配置用户环境变量 `MUSIC_STUDIO_SF2`。
* **Google Drive（Windows 同步）**：同样设为**离线可用 / 镜像模式**，避免云端流式占位导致冲突副本。
* **本地沙盒**：未装云盘前可将 `MUSIC_STUDIO_HOME` 设为 `D:\MusicStudioSandbox`。

---

## 3. MacBook 直接交给 Codex 的分批开工任务单

> **进度说明**：**A 类脚手架（`check_env.py` / `init_song.py`）、B 类旋律锁定无损校验器（`verify_lock.py`）与 C 类本地渲染响度脚本（`render_audio.py`）均已落地并通过 88 项自动化单测、独立反例回归及真实 FluidSynth 端到端 DSP 验收**！新机配完环境后直接跑一遍 `python scripts/check_env.py --strict` 与 `python -m pytest scripts/tests/ -v` 即可进入 M2~M3 试跑；下方两批任务单保留作为复现与后续重构参考。
>
> **省额原则**：
> - 直接在本地 Codex App / CLI 里执行开发，**不要通过 Antigravity 命令行转调**（避免两边同时扣额）。
> - 先按上文手动装好工具和 `.venv`，不让模型消耗额度排障装环境。

当前版本已包含两个脚本。以下任务单保留为开发背景。验收请先用 `python -m pytest -q scripts/tests`，随后在独立目录中指定新报告名和新 WAV 路径实测。正弦测试仅验证流程，正式渲染仍需本地授权音色与人工复听。

### 任务 1（高推理档位 `High` · 核心先做）：旋律锁定无损校验器 `verify_lock.py`

直接复制给 Codex：

```text
请先阅读 ~/.agents/skills/music-studio/SKILL.md、references/design-spec.md（重点 §5.2）、scripts/README.md、templates/locks.yaml 与 templates/lyric-map.yaml。
仅在唯一本地真源目录 ~/.agents/skills/music-studio/ 下开发，使用独立虚拟环境 ~/venvs/music-studio/bin/python 跑测：

1. 编写 scripts/verify_lock.py：
   - 仅使用 mido 读取原始整数 tick（严禁引入 pretty_midi 或转成浮点秒）。
   - 将 note_on(velocity=0) 严格等价为 note_off；同音高重叠音符按 FIFO 配对。
   - 仅当新旧 MIDI 的 ticks_per_beat 不同时，用 Python 标准库 fractions.Fraction 做精确有理数拍归一化，禁止四舍五入。
   - 实现默认拒绝（default_deny）策略：读取 locks.yaml，凡未在 editable 白名单内的轨道、段落、新增轨或全局元事件（tempo/time_signature/key_signature）有任何差异均判 FAIL。
   - 支持 CLI：
     python scripts/verify_lock.py --base <v1.mid> --candidate <v2.mid> --locks <locks-v1.yaml> --report <lock-diff-v2.md>
     退出码：0 = PASS，1 = FAIL（含差异明细），2 = BLOCKED/参数或契约错误（必检项未检不得返回 0）。
2. 编写 scripts/tests/test_verify_lock.py，必须覆盖至少 6 类反例与边界用例：
   - 锁定旋律某音符起始或时值偏移 ±1 tick -> FAIL
   - 同音高重叠音符 FIFO 配对不误判 -> PASS/FAIL 准确
   - note_on(velocity=0) 与标准 note_off 互换 -> PASS（不误报）
   - 轨道改名或顺序重排但受保护内容被删改 -> FAIL（按内容/角色追踪）
   - 480 TPQ 与 960 TPQ 无损等价转换 -> PASS（不误报）
   - 锁定区内 tempo 元事件微小偏移，或在 editable 之外静默加了一轨 -> FAIL
3. 运行 pytest 全部通过后汇报改动文件清单与测试命令结果。
```

### 任务 2（中推理档位 `Medium`）：本地试听渲染与响度对齐 `render_audio.py`

```text
请先阅读 ~/.agents/skills/music-studio/references/design-spec.md（重点 §5.1）与 scripts/README.md。
在 ~/.agents/skills/music-studio/ 下使用 ~/venvs/music-studio/bin/python 编写并测试：

1. scripts/render_audio.py：
   - 调用本机 FluidSynth + MUSIC_STUDIO_SF2 将多轨 MIDI 渲染为 WAV（24-bit / 48 kHz）；未配置 SoundFont 时默认报 BLOCKED，仅显式传 --test-synth 时启用纯 Python 正弦波合成用于自动化单元测试。
   - 使用 pyloudnorm 计算整段综合响度（Integrated LUFS），默认对齐到 -18.0 LUFS，确保对比组差值 <= 0.5 LU。
   - 真峰值保护 <= -1.0 dBTP：若对齐后峰值超标，整体按安全余量下调增益并记录实际 LUFS（禁止硬限幅削波）。
   - 支持 --also-raw 选项（用于局部改轨 v2 同时输出响度匹配版与原始动态响度版，避免抹平段落力量抬升）。
2. 编写 scripts/tests/test_render_audio.py（单测模式使用 --test-synth 验证响度对齐与峰值保护逻辑）并用 pytest 跑通。
```

### 验收闭环（回到 Antigravity）

上述 2 批任务完成后，回到 Antigravity 发送：
> 请审阅 `~/.agents/skills/music-studio/scripts/` 下刚落地的 `verify_lock.py` 与 `render_audio.py`，独立构造 1 tick 偏移和额外边界反例跑回归验证；通过后用 `skill-packager` 同步回 `agent-grimoire` 并出脱敏终审回执。
