---
name: vlog-auto-edit
description: >-
  本地旅行 Vlog 自动剪辑流水线。当用户提供出行照片/视频文件夹（如手机 + 运动相机混拍）要求自动剪辑成 Vlog、切换横屏/竖屏画幅、自动生成去 AI 味旁白配音字幕、或基于粗剪审片页微调后出 4K 成片时触发。
---

# 本地旅行 Vlog 自动剪辑（`vlog-auto-edit`）

将确定性的媒体处理完全交给本技能目录 `scripts/` 下的本地 Python 脚本执行；Agent 仅负责语义看片、导演排片、写去 AI 味极简旁白与处理用户修改意见。

核心架构与参数契约以 [architecture-v2.md](references/architecture-v2.md) 和默认风格卡 [japanese-nc-essay.yaml](styles/japanese-nc-essay.yaml) 为单一真相源。下文 `<SKILL_DIR>` 指本 `SKILL.md` 所在目录，运行时工作区默认取环境变量 `VLOG_HOME`（未设置时优先复用就地 `.venv`，否则默认 `~/vlog-studio`）。

## 步骤

### 0. 环境就绪检查（首次在新机运行）

先定位本技能目录 `<SKILL_DIR>`，检查 `$VLOG_HOME/.venv` 与 `$VLOG_HOME/.tools/env/bin/ffmpeg` 是否存在；若尚未初始化，征得用户同意后执行：

```bash
bash "<SKILL_DIR>/scripts/setup_env.sh"
```

后续每次执行脚本前先加载环境变量：

```bash
source "<SKILL_DIR>/scripts/env.sh"
```

### 1. 确认最小输入并运行本地入库与初筛（`prepare`）

向用户确认 3 项关键信息（未提供时用安全默认值，不追问琐碎细节）：
1. 原始素材文件夹路径与本次项目名（落盘至 `$VLOG_HOME/projects/<trip_name>`）。
2. 目标画布模式：`landscape_compat`（默认，16:9 横屏主画布兼容竖屏）、`pure_landscape` 或 `pure_portrait`。
3. 色彩与音频选项：Pocket / 运动相机是否开启了 `dlog_m` 或机内 `baked_nc`（默认 `bt709`）、出行城市名、可选 BGM 路径与本人 10~20s 克隆干声路径。

运行确定性入库与初筛命令：

```bash
source "<SKILL_DIR>/scripts/env.sh"
python "<SKILL_DIR>/scripts/run_pipeline.py" prepare \
  --input-dir "<素材路径>" --project "$VLOG_HOME/projects/<trip_name>" \
  --city "<城市>" --pocket-color "<bt709|dlog_m|baked_nc>"
```

- **完成标准**：生成 `media_manifest.json`（含 `machine` 分区）、`candidate_batches.json` 与 `bgm_analysis.json`（如有 BGM）。

### 2. 三级漏斗语义看片并落盘 `semantic` 分区

读取 `candidate_batches.json`：
- **常规量（`delegate_to_flash_subagent: false`）**：按批次用多模态读图/读视频工具查看 480p 代理视频（画面左上角已烧录 `clip_id` 与源时间码）或照片代理，结合 `machine.clips` 中的音频转写与响度，为每条候选打分并归纳语义标签。
- **超大素材包（`delegate_to_flash_subagent: true`）**：按批次并行派发轻量视觉子代理看片，要求只返回严格 JSON 摘要，避免占满主对话上下文。

将所有候选的语义结论写入 `media_manifest.json` 的 `semantic.clips.<clip_id>`（含 `summary`、`shot_size`、`mood`、`score`、`role`），保持 `machine` 分区原样不动。后续换风格、改时长或调顺序全部复用该 JSON，不再重复看片。
- **完成标准**：`media_manifest.json` 中每条候选片段均具备完整 `semantic` 记录。

### 3. 导演排片与去 AI 味旁白创作（生成 `edit_plan.json`）

结合 `media_manifest.json`、`bgm_analysis.json` 与所选风格卡（默认 `styles/japanese-nc-essay.yaml`），编写 `$VLOG_HOME/projects/<trip_name>/edit_plan.json`：
- **叙事节奏**：3~5 秒高光钩子开场 → 按时间/场景流推进（参考 BGM 的 `intro / verse / chorus / outro` 能量段落）→ 情绪空镜收尾；120fps 高帧率候选按情绪节点设 `slowmo_factor: 2.0`。
- **旁白约束**：总旁白时长控制在全片 `15%~22%`；只在章节切换、画外小插曲与结尾收束时开口，单句 `6~16` 字，省书面主语，写具体体感（像深夜发给朋友的微信语音备忘），避开风格卡 `banned_phrases` 中的宣传片词汇；按槽位时长 `× 3.5 字/秒 × 0.9` 控制字数。
- **完成标准**：`edit_plan.json` 落盘，所有 `clip_id` 均存在于 `media_manifest.json`。

### 4. 生成 720p 粗剪与本地审片页（`preview`）并等待人工确认

运行预览渲染（自动执行排版、Pillow 纸感画册渲染、分句克隆配音、零错字 ASS 字幕与离线三轨混音）：

```bash
source "<SKILL_DIR>/scripts/env.sh"
python "<SKILL_DIR>/scripts/run_pipeline.py" preview \
  --project "$VLOG_HOME/projects/<trip_name>"
```

告知用户直接打开 `$VLOG_HOME/projects/<trip_name>/review.html` 观看 720p 粗剪、检查告警日志（如有超长旁白或需捞回 `rejected_contact_sheet.jpg` 里的片段），通过自然语言或导出 `review_feedback.json` 提出微调，修改 `edit_plan.json` 后重跑 `preview`（TTS 缓存会自动命中未改动句子）。
- **完成标准**：产出可播放的 `preview_720p.mp4` 与 `review.html`，且用户确认进入终版导出。

### 5. 导出终版成片与达芬奇工程（`final`）

收到用户确认后运行终版渲染（仅对入选原片做一次 HDR/LUT 映射与硬件加速 4K/1080p 导出，并生成带 `spatialConform="none"` 与三条分轨 WAV 的 `output/timeline.fcpxml`）：

```bash
source "<SKILL_DIR>/scripts/env.sh"
python "<SKILL_DIR>/scripts/run_pipeline.py" final \
  --project "$VLOG_HOME/projects/<trip_name>"
```

- **完成标准**：`output/final_<canvas_mode>.mp4` 与 `output/timeline.fcpxml` 通过 `ffprobe` 与 XML 合法性核验并交付路径。
