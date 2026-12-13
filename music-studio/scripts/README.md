# `music-studio/scripts/` 通用代码目录

本目录存放 `music-studio` 工作流的**通用可执行脚本**（随 GitHub 仓库多端同步；私人单曲的原词、MIDI、音频与 Logic 工程统一存放在独立的 Google Drive 作品库 `$MUSIC_STUDIO_HOME`，严禁放进本目录）。

## 双模型代码编写分工（已对齐）

在 **Google AI Ultra（Antigravity）+ ChatGPT Plus（Codex `gpt-6.3-astra High`）** 前提下，按**出错代价**与**本机调试成本**分工：

| 类别 | 规划脚本 | 主写方 | 审阅与测试方 |
| :--- | :--- | :--- | :--- |
| **A. 工程脚手架与体检** | `check_env.py`、`init_song.py` | **Antigravity** | Antigravity 本机跑测；Codex 按需抽审 |
| **B. 旋律锁定无损校验器** | `verify_lock.py` + 单元测试 | **Codex (`gpt-6.3-astra High`)** | Codex 写单测；Antigravity 独立构造反例（含仅偏移 1 tick 边界）并跑回归 |
| **C. 本地渲染与响度对齐** | `render_audio.py` | **Antigravity** | Codex 审 Integrated LUFS 算法；Antigravity 实测输出音频 |
| **D. 跨端单向调用适配器** | `invoke_codex.py`（M4） | **Antigravity** | Codex 审调用契约；Antigravity 端到端跑测 |

> **分工要点**：B 类校验器若因浮点舍入或跨轨归一化失准，会让旋律误改悄然通过，出错代价最高，优先留给 Codex 主写；D 类高度依赖本机终端编码与代理调试，由调用方 Antigravity 主写可避免反复消耗 Plus 额度。
