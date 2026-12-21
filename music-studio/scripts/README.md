# `music-studio/scripts/` 通用代码目录

本目录存放 `music-studio` 工作流的**通用可执行脚本**（随 GitHub 仓库多端同步；私人单曲的原词、MIDI、音频与 Logic 工程统一存放在独立的 Google Drive 作品库 `<MUSIC_STUDIO_HOME>`，严禁放进本目录）。

> **唯一本地编辑真源**：所有脚本与单测开发一律在 `~/.agents/skills/music-studio/` 中进行，本地验证通过后再通过 `skill-packager` 单向同步到公开仓库 `agent-grimoire/music-studio/`，避免两份副本漂移。

## 代码编写分工（开发期保主控额度方案）

为保护主控（Google AI Ultra）的日常工作额度，同时避免把 ChatGPT Plus（Codex）额度浪费在装环境与双边转调上，脚本开发期采用**“用户本机装环境 → 直接在 Codex 编写 → Antigravity 轻量验收与同步”**的单向协作：

| 类别 | 脚本 | 状态与主写方（建议档位） | 审阅与测试方 |
| :--- | :--- | :--- | :--- |
| **A. 工程脚手架与体检** | `check_env.py`、`init_song.py`、`tests/test_scaffold.py` | **已落地**（按终审新规更新并通过单测） | 已含云盘冲突副本扫描与 SoundFont 检查 |
| **B. 旋律锁定无损校验器** | `verify_lock.py` + `tests/test_verify_lock.py`（原 63 项，另补 2 项） | **已落地** · Codex（High） | 已通过 63 项单测及 Antigravity 独立 8 项 1 tick / 跨 TPQ / 表达锁定对抗反例回归 |
| **C. 本地渲染与响度对齐** | `render_audio.py` + `tests/test_render_audio.py`（原 11 项，另补 3 项） | **已落地** · Codex（Medium） | 已通过 11 项单测与真实 FluidSynth + SoundFont 端到端 DSP 验收（待 M2~M3 人耳复听） |
| **D. 跨端单向调用适配器** | `invoke_codex.py` | **推迟至 M4**（M1～M3 不写） | 待 M4 需自动跨端接力时再按实测补齐 |

> **关键省额红线**：
> 1. **禁止双边计费**：批量写码时请直接在本地 Codex App / CLI 发起，不要让 Antigravity 经由 `codex exec` 转调写代码。
> 2. **环境手动装一次**：FluidSynth、FFmpeg、免费 `.sf2` 音色库与 Python `.venv` 按 [../references/env-setup.md](../references/env-setup.md) 手动安装，不烧模型额度排障。

## B 类校验器（`verify_lock.py`）硬规范

1. **只用 `mido` 原始整数 tick，禁用 `pretty_midi`**：避免浮点秒换算引入舍入误差。
2. **标准 MIDI 语义归一化**：`note_on(velocity=0)` 严格等价于 `note_off`；同音高重叠音符按 FIFO（先进先出）配对；仅当新旧文件 `ticks_per_beat` 不同时，使用标准库 `fractions.Fraction` 做精确有理数归一化，禁止量化舍入。
3. **默认拒绝（Default-Deny）**：读取 `specs/locks-v1.yaml`，凡不在 `editable` 白名单内的任何轨道、段落、静默新增轨或全局元事件（`tempo` / `time_signature` / `key_signature`），只要有 1 条差异即判 `FAIL`。
4. **退出码契约**：`0 = PASS`、`1 = FAIL`、`2 = BLOCKED`（缺文件、契约非法或必检项未检，严禁返回 `0`）。
5. **强制反例单测集**（至少 6 类）：
   - 锁定音符起音或时值偏移 ±1 tick → `FAIL`
   - 同音高重叠音符 FIFO 配对 → 不误报/不漏报
   - `note_on(vel=0)` 与 `note_off` 互换 → `PASS`（不误报）
   - 轨道改名或顺序重排但受保护音符被篡改 → `FAIL`
   - `480 TPQ ↔ 960 TPQ` 无损等价转换 → `PASS`（不误报）
   - 锁定区速度元事件微移，或在 `editable` 之外静默新增轨道 → `FAIL`

## 脚本 CLI 速查（A / B / C 类均已落地）

### A 类：环境体检与单曲脚手架

- **本机环境只读体检（含 SoundFont 与云盘冲突副本 `*(1)*` 扫描）**：
  ```bash
  python scripts/check_env.py
  python scripts/check_env.py --json --strict
  ```
- **初始化单曲首轮最小目录（5 目录 + 3 状态文件）**：
  ```bash
  python scripts/init_song.py song-001 --studio-home "<MUSIC_STUDIO_HOME>" --dry-run
  python scripts/init_song.py song-001 --studio-home "<MUSIC_STUDIO_HOME>" --lyrics-file "<原词.md>"
  ```
- **运行脚手架单元测试**：
  ```bash
  python -m pytest scripts/tests/test_scaffold.py -v
  ```

### B / C 类：旋律锁定校验与本地渲染响度对齐
- **旋律锁定无损校验**：
  ```bash
  python scripts/verify_lock.py --base midi/v1.mid --candidate candidates/v2/chorus-v2.mid --locks specs/locks-v1.yaml --report specs/lock-diff-v2.md
  ```
- **FluidSynth 渲染与 `-18 LUFS` 响度匹配（`v2` 加 `--also-raw` 同时留原动态版）**：
  ```bash
  python scripts/render_audio.py --midi candidates/v2/chorus-v2.mid --out candidates/v2/chorus-v2-matched.wav --also-raw candidates/v2/chorus-v2-raw.wav
  ```
- **运行全部自动化单测**：
  ```bash
  python -m pytest scripts/tests/ -v
  ```

## 重跑与保护已有文件

每轮为 `--report`、`--out`、`--also-raw` 指定未占用的路径，音频后缀用 `.wav`。既有文件保留，遇到冲突返回 2。报告使用排他创建，音频在同卷暂存后用硬链接创建，文件系统不支持硬链接时请改用本地支持的卷。两份音频依次写入，发生并发冲突或中断时先核对两份输出再重跑。

锁定契约 v1 的 `editable` 仅支持 `tracks`、`sections`、`allow_new_tracks_with_roles`、`global_allow`。有未知键时返回 BLOCKED，请先明确其含义。
