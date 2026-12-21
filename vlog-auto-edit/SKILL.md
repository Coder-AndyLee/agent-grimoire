---
name: vlog-auto-edit
description: >-
  本地旅行 Vlog 自动剪辑流水线。当用户提供出行照片/视频文件夹（如手机 + 运动相机混拍）要求自动剪辑成 Vlog、根据视频画面内容推荐合适配乐、切换横屏/竖屏画幅、自动生成去 AI 味旁白配音字幕、或基于粗剪审片页微调后出 4K 成片时触发。
---

# 本地旅行 Vlog 自动剪辑（`vlog-auto-edit`）

配音需要单独确认声音来源和使用授权。仅获准写旁白稿时只交文字，不启动含声音克隆的预览。音乐分析失败时保留旧绑定，检查分析文件和项目配置一致后再渲染。

将确定性的媒体处理完全交给本技能目录 `scripts/` 下的本地 Python 脚本执行；Agent 仅负责语义看片、按画面内容推荐配乐、导演排片、写去 AI 味极简旁白与处理用户修改意见。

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
3. 色彩与音频选项：Pocket / 运动相机是否开启了 `dlog_m` 或机内 `baked_nc`（默认 `bt709`）、出行城市名、可选本地 BGM 路径（未提供则在看片后推荐）与本人 10~20s 克隆干声路径。

运行确定性入库与初筛命令（如已有本地 BGM 可直接追加 `--bgm`，系统会持久化到 `trip.yaml`；未传时不会自动盲选目录里的音频）：

```bash
source "<SKILL_DIR>/scripts/env.sh"
python "<SKILL_DIR>/scripts/run_pipeline.py" prepare \
  --input-dir "<素材路径>" --project "$VLOG_HOME/projects/<trip_name>" \
  --city "<城市>" --pocket-color "<bt709|dlog_m|baked_nc>" \
  [--bgm "<可选本地音频路径>"]
```

- **完成标准**：生成 `media_manifest.json`（含 `machine` 分区）、`candidate_batches.json` 与 `bgm_analysis.json`（仅在传入 `--bgm` 时生成）。

### 2. 三级漏斗语义看片并落盘 `semantic` 分区

读取 `candidate_batches.json`：
- **常规量（`delegate_to_flash_subagent: false`）**：按批次用多模态读图/读视频工具查看 480p 代理视频（画面左上角已烧录 `clip_id` 与源时间码）或照片代理，结合 `machine.clips` 中的音频转写与响度，为每条候选打分并归纳语义标签。
- **超大素材包（`delegate_to_flash_subagent: true`）**：默认在本机按批看片，用素材 ID 核对已看、失败和剩余数量。只有用户授权委派和素材共享、宿主支持时才分派。只返回必要的 JSON 摘要。

将所有候选的语义结论写入 `media_manifest.json` 的 `semantic.clips.<clip_id>`（含 `summary`、`shot_size`、`mood`、`score`、`role`），保持 `machine` 分区原样不动。后续换风格、改时长或调顺序全部复用该 JSON，不再重复看片。
- **完成标准**：`media_manifest.json` 中每条候选片段均具备完整 `semantic` 记录。

### 2.5 按视频内容智能推荐配乐与节拍分析（无 BGM 或需换歌时触发）

若项目尚未生成 `bgm_analysis.json`（步骤 1 未指定 BGM），或用户明确要求重新挑配乐：

1. **汇总画面气质画像**：从 `media_manifest.json` 的 `semantic` 分区归纳核心场景、主导情绪、白天/黄昏/夜景占比、城市气质、预计成片时长与当前风格卡调性。
2. **按人声冲突选曲**：
   - **开启旁白（默认）**：优先推荐纯音乐 / 器乐 / 轻爵士 / 后摇 / 钢琴吉他或人声克制、留白足的氛围曲，避免主唱人声与旁白打架。
   - **纯画面 / 节奏卡点**：可放宽至贴合氛围的人声曲目。
3. **本地曲库与个人品味联动（均为可选、松耦合）**：
   - 若 `$VLOG_HOME/bgm/` 下有本地音频文件，先列出文件名纳入优先备选。
   - 若本机已安装 `netease-playlist` 技能，可通过其 CLI（`profile show --json`）读取音乐偏好避开雷区，并在用户需要时生成网易云试听歌单；未安装时直接跳过，不强依赖。
4. **结构化输出 3~5 首备选**：分 2~3 种情绪方向，每首标明：曲名/歌手、匹配的具体画面片段理由、**估计 BPM/节奏感**（明确标注为估计值，真实 BPM 以脚本分析为准）、人声密度与建议起播位置（`bgm_offset_sec`）。若成片拟公开发布（B 站 / 小红书 / 抖音 / YouTube），同时给出免版权检索关键词，并提示可在终版加 `--export-no-bgm` 导出无 BGM 母带后用平台正版曲库配乐。
5. **合规边界**：严禁对接第三方版权音乐解析/免费无损下载站，严禁对 `.ncm` 等 DRM 加密文件做解密；本地音频文件必须由用户通过合法渠道准备（支持 `.mp3`/`.wav`/`.m4a`/`.aac`/`.flac`）。
6. **人工暂停与无 BGM 兜底**：
   - 输出推荐后**暂停等待用户选歌并提供本地音频路径**，拿到路径后运行秒级独立分析（不重跑素材初筛与 Whisper）：
     ```bash
     source "<SKILL_DIR>/scripts/env.sh"
     python "<SKILL_DIR>/scripts/run_pipeline.py" analyze-bgm \
       --project "$VLOG_HOME/projects/<trip_name>" --bgm "<本地音频路径>"
     ```
   - 若用户暂时没有合适音频，征得同意后可先无 BGM 进入步骤 3/4 出粗剪；后续补歌时执行上面的 `analyze-bgm`、更新 `edit_plan.json` 后重跑 `preview` 即可（如需彻底清除旧 BGM，可加 `--clear`）。
- **完成标准**：已生成对应新曲的 `bgm_analysis.json`，或用户确认本轮先走无 BGM 兜底。

### 3. 导演排片与去 AI 味旁白创作（生成 `edit_plan.json`）

结合 `media_manifest.json`、`bgm_analysis.json`（如有）与所选风格卡（默认 `styles/japanese-nc-essay.yaml`），编写 `$VLOG_HOME/projects/<trip_name>/edit_plan.json`：
- **BGM 字段契约**：
  - 写入 `bgm_path`（指向当前选定音频，无 BGM 时留空 `""`）；若需从前奏之后（如副歌或主旋律段）起播，写入 `bgm_offset_sec`（默认 `0.0`）。
  - **卡点时间换算**：`bgm_analysis.json` 中的 `beats_sec` 与 `sections` 均相对原曲 0 秒，排片时切点对应时间线时刻为 **`beat_sec - bgm_offset_sec`**（片段设了 `slowmo_factor` 时按放慢后的实际输出时长对齐时间线）。
- **叙事节奏**：3~5 秒高光钩子开场 → 按时间/场景流推进（参考 BGM 的 `intro / verse / chorus / outro` 能量段落）→ 情绪空镜收尾；120fps 高帧率候选按情绪节点设 `slowmo_factor: 2.0`。
- **旁白约束**：总旁白时长控制在全片 `15%~22%`；只在章节切换、画外小插曲与结尾收束时开口，单句 `6~16` 字，省书面主语，写具体体感（像深夜发给朋友的微信语音备忘），避开风格卡 `banned_phrases` 中的宣传片词汇；按槽位时长 `× 3.5 字/秒 × 0.9` 控制字数。
- **完成标准**：`edit_plan.json` 落盘，所有 `clip_id` 均存在于 `media_manifest.json`，且已正确填写 `bgm_path` 与 `bgm_offset_sec`（如适用）。

### 4. 生成 720p 粗剪与本地审片页（`preview`）并等待人工确认

运行预览渲染（自动执行排版、Pillow 纸感画册渲染、分句克隆配音、零错字 ASS 字幕与离线三轨混音——BGM 会自动先做响度归一、支持 `bgm_offset_sec` 截取、淡入淡出与短曲交叉淡化循环）：

```bash
source "<SKILL_DIR>/scripts/env.sh"
python "<SKILL_DIR>/scripts/run_pipeline.py" preview \
  --project "$VLOG_HOME/projects/<trip_name>"
```

告知用户直接打开 `$VLOG_HOME/projects/<trip_name>/review.html` 观看 720p 粗剪、检查告警日志（如有超长旁白或需捞回 `rejected_contact_sheet.jpg` 里的片段），通过自然语言或导出 `review_feedback.json` 提出微调，修改 `edit_plan.json`（或换歌重跑 `analyze-bgm`）后重跑 `preview`（TTS 缓存会自动命中未改动句子）。
- **完成标准**：产出可播放的 `preview_720p.mp4` 与 `review.html`，且用户确认进入终版导出。

### 5. 导出终版成片与达芬奇工程（`final`）

收到用户确认后运行终版渲染（仅对入选原片做一次 HDR/LUT 映射与硬件加速 4K/1080p 导出，并生成带 `spatialConform="none"` 与三条分轨 WAV 的 `output/timeline.fcpxml`；若需在公开发布平台使用平台内置正版曲库，可追加 `--export-no-bgm` 同步导出无 BGM 成片母带）：

```bash
source "<SKILL_DIR>/scripts/env.sh"
python "<SKILL_DIR>/scripts/run_pipeline.py" final \
  --project "$VLOG_HOME/projects/<trip_name>" \
  [--export-no-bgm]
```

- **完成标准**：`output/final_<canvas_mode>.mp4`（及可选 `output/final_<canvas_mode>_no_bgm.mp4`）与 `output/timeline.fcpxml` 通过 `ffprobe` 与 XML 合法性核验并交付路径。
