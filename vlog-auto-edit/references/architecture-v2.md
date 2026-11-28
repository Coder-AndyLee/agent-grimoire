# 旅行 Vlog 自动剪辑方案 v2.1（双盲终审修订定稿）

> 权威基线：已综合主控、Claude Opus、Gemini 4 Carbon 三轮评审与本机（Apple M5 Pro / 48GB / macOS 26.5.1）实测证据修订。所有确定性处理均固化为 `scripts/` 下的本地 Python 代码，AI 仅负责语义看片、导演排片与极简文案创作。

## 1. 核心架构与实测环境基线

- **主力渲染**：本地原生 arm64 `FFmpeg 9.1`（`hevc_videotoolbox` 硬件编码 + `MoltenVK` 驱动的 M5 Pro GPU `libplacebo`）+ Python `numpy/soundfile` 离线三轨母带混音 + 轻量本地 HTML 审核页。
- **达芬奇逃生舱**：用 Python 标准库 `xml.etree.ElementTree` 直接生成 FCPXML v1.10（显式写 `spatialConform="none"` 与分轨音频），不依赖无 FCPXML 适配器的 OTIO。
- **分辨率与缩放红线**：
  - 横屏默认 `3840×2160`（720p 预览 `1280×720`）；竖屏默认 `1080×1920`（4K 横片裁 9:16 有效宽仅 `1215px`，输出 `1080p` 才能守住 `≤1.5×` 清晰度红线）。
  - 所有边框、间距、EXIF 字卡与 ASS 字幕尺寸均以 **1080p 为基准**，渲染时按 `H/1080` 等比缩放；ASS 固定 `PlayResY=1080` 由 `libass` 自动缩放。
- **分流色彩链路（三路隔离）**：
  1. `bt709`（普通 8/10-bit）→ 直通 + 可选单次日系 NC `lut3d`；
  2. `hlg` / `pq`（小米 17 PM 10-bit HDR）→ `MoltenVK` + `libplacebo=tonemapping=hable:colorspace=bt709:color_primaries=bt709:color_trc=bt709:format=yuv420p` + 可选 NC `lut3d`；
  3. `dlog_m`（Pocket 4P Log）→ 严禁走 HDR tonemap，固定走 `lut3d(官方 D-Log M->709)` 再叠 NC `lut3d`；
  4. `baked_nc`（Pocket 机内已开 NC，由 `trip.yaml` 按设备/目录声明）→ 跳过风格 LUT 防双重叠色。

## 2. 三级看片漏斗与 `media_manifest.json` 契约

1. **一级本地初筛（脚本固化，筛掉 ~70% 明显废片）**：
   - `PySceneDetect` 切镜头 → OpenCV 计算锐度（夜景放宽）与运动抖动，截出 `1.8~10s` 稳态子区间；
   - **音频救援通道**：高能量峰值或 `mlx-whisper` 检出人声/笑声的片段标 `audio_highlight=true` 豁免视觉淘汰；
   - **时间轴保底与可捞回**：每 30 分钟行程保底留 1 段空镜；淘汰片不删除，落盘 `rejected_contact_sheet.jpg` 供人工捞回；
   - 两档代理：**480p 看片代理**（烧录 `clip_id` + 源时间码防模型张冠李戴）与 **720p 审片代理**。
2. **二级多模态看片与落盘**：单批 `≤18` 段（总长 `≤90s`），超量拆给轻量 `flash` 子代理并行看片仅收回 JSON 摘要；结果写入 `media_manifest.json` 的 `semantic` 分区，后续改风格/调时长全部读 JSON 不重复看视频。
3. **双区 Schema 隔离（重跑脚本绝不覆盖 AI 判断）**：
   - `machine` 分区（脚本维护）：内容哈希 `clip_id`、源文件路径、`src_in/src_out`、前后余量 `head_handle/tail_handle`、`highlight_peak_sec`、校准后本地时间与 GPS、`color_profile`、真实方向/fps/慢动作标记、Apple Vision 主体框与底部 15% 占用、音频转写/响度/`audio_highlight`、`cluster_id`。
   - `semantic` 分区（AI 维护）：画面描述、景别、情绪、光影明暗、综合评分、推荐角色（hook/establish/detail/climax/outro）、`rubric_version`。

## 3. 横竖屏双模式（MVP v0.1 固化范围）

- **模式 B（日常主力：`landscape_compat` 16:9 横屏主画布兼容竖屏）**：全面禁用廉价高斯模糊背景。
  - 横片直出；
  - 单张竖照 → **Pillow 整帧渲染纸感画册 PNG**（暖纸 `#F4F1EA` / 夜景暖炭黑 `#141413` + 1.5% 颗粒 + 细框 + 右下角 EXIF 字卡，支持城市名从 `trip.yaml` 注入）；
  - 竖视频 → **低饱和均值取色暗房框**（压暗降饱和哑光底 + 2px 细边）。
- **模式 A（储备能力：`pure_landscape` / `pure_portrait` 统一裁切）**：
  - Apple Vision 检测主体框 → 静态锁死裁切；触发双人宽距（`>0.45w`）、大风光或裁切损失 `>60%` 时**禁止硬裁**，自动降级为暖炭黑居中画框。
- **v0.2 延后扩展接口**：`sendcmd/cvxpy` 动态平滑跟拍、异构双/三联 `xstack`、接触印相快切相册、OpenFilm 透明片头字卡。

## 4. 画面 → 极简文案 → 本地克隆配音 → 零错字字幕 → 离线三轨混音

1. **去 AI 味文案**：旁白时长严格控在全片 **`15%~22%`**（硬上限 `45%`），单句 `6~16` 字，仅在章节切换、画外小插曲、结尾开口，大风光与音乐高潮强制闭嘴，拉黑营销号词汇。
2. **本人克隆配音（本地 `mlx-audio 0.6.8`）**：
   - 使用 `Qwen3-TTS-12Hz-1.7B-Base-8bit` 零样本克隆（干声 `10~20s` 裁静音归一，**强制提供 `ref_text`**——未填时由 `mlx-whisper` 自动转写以激活 `_generate_icl` 高还原克隆）；
   - 语速微调统一用 FFmpeg `atempo`（`0.92~1.08`，不依赖源码未实现的 `speed` 参数）；数字先转中文读法；按 `文本+模型+参数` 哈希缓存 WAV 并固定随机种子；可选开 `mlx-whisper` 质检（字错率 `CER > 8%` 自动换种子重抽防吞字复读）。
3. **分句合成 = 采样级零错字 ASS 字幕（免装 MFA / FunASR）**：
   - 每条字幕（`≤16` 字）逐句独立合成 WAV，裁净首尾静音后由代码排入时间轴与句间气口（`0.2s`）——**起止毫秒为精确数学真值，字幕文字直取原稿（0 错字）**；使用 `assets/fonts/LXGWWenKai-Regular.ttf`（`fontsdir` 显式加载），底部 15% 有人脸时抬高 `MarginV`。
4. **Python 离线三轨预混母带**：
   - 用 `numpy/soundfile` 直接按时间轴离线生成三条等长 48kHz WAV：`track_voice.wav`（80Hz 高通）、`track_ambient.wav`（`afftdn` 轻降噪 + 旁白时柔降 `-8dB` + `0.8s` J-cut / `0.6s` L-cut 交错淡入淡出）、`track_bgm.wav`（确定性时间包络柔降 `-7dB`）；最终合流并双遍 `loudnorm` 至 `-15 LUFS`，同时将三条分轨直接写入 `timeline.fcpxml`。

## 5. 5 步固化脚本清单

| 脚本 | 职责（全部本地代码确定性执行） | 核心产物 |
|---|---|---|
| `scripts/01_ingest.py` | 扫素材、读 `displaymatrix`/EXIF、时区校正、标 HDR/慢动作/机内 NC、生 480p/720p 代理 | `media_manifest.json` (`machine`区) |
| `scripts/02_analyze.py` | 稳态切段、视觉初筛 + 音频救援 + 行程兜底、Vision 主体框、口播转写、BGM 鼓点分段 | 更新 `media_manifest.json`、`candidate_batches.json`、`bgm_analysis.json`、`rejected_contact_sheet.jpg` |
| `scripts/03_reframe_layout.py` | 按画布模式生成标准化片段计划（横片/纸感画册 PNG/暗房框/安全裁切参数） | `layout_plan.json` + 预渲染竖照 PNG |
| `scripts/04_narrate_sub.py` | 字数校验、分句克隆配音（缓存+CER质检+`atempo`收敛）、生成零错字 `subtitles.ass` | `narration/` 分句 WAV、`narration_timeline.json`、`subtitles.ass` |
| `scripts/05_render_review.py` | Python 离线三轨母带 + 双阶段 `hevc_videotoolbox` 渲染（720p+`review.html` / 4K+`timeline.fcpxml`） | `preview_720p.mp4`、`review.html`、`final_4k.mp4`、`timeline.fcpxml` |
