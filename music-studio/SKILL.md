---
name: music-studio
description: >-
  AI 辅助音乐创作与多轨制作工作流。当用户提供原创歌词、哼唱录音、纯音乐/配乐需求或已有 MIDI 要求作曲、多版盲听选曲、锁定主旋律后局部改轨、输出标准多轨 MIDI 供 Logic Pro 制作、或跨设备接续个人音乐工作室工程时触发。
---

# Music Studio（AI 音乐创作工作流）

校验与渲染均使用新的报告名与 WAV 路径。输出已存在时停止，保留旧文件并选择新版本路径。校验返回 2 代表检查未完成，不得晋升。

创作者只负责灵感、原创歌词、试听反馈和审美定稿；Agent 负责将自然语言转化为可执行的作曲、编曲、盲听渲染、无损锁定校验与交接文档。

完整设计规格、双模型分工边界与验收标准以 [references/design-spec.md](references/design-spec.md) 为单一真相源；MacBook / PC 环境配置、免费音色库与 Codex 开工指南见 [references/env-setup.md](references/env-setup.md)；历史调研与选型论证见 [references/codex-context.md](references/codex-context.md)。下文 `<SKILL_DIR>` 指本 `SKILL.md` 所在目录，私人作品库根目录由环境变量 `MUSIC_STUDIO_HOME`（或本机 `~/.config/music-studio/local.json`）指定，严禁将私人作品写入本技能或公开仓库目录。

## 核心硬约束

1. **原稿保护与基本可唱性**：原词单独保存于 `lyrics/original.md`，先检查中文四声走向、词义重音、多音字、单句换气点与合理人声音域，优先调旋律与节奏；确需改词须列原句、建议与理由，经用户确认后才写新稿。
2. **盲听防干扰与响度标准**：旋律候选必须使用相同代唱音色、隐藏来源编号，并通过 FluidSynth + 本机免费 GM SoundFont 渲染后统一匹配 Integrated LUFS（目标 **`-18 LUFS`**，候选差值 **≤ `0.5 LU`**，真峰值 **≤ `-1 dBTP`**；超峰时整体下调增益，禁止硬限幅）。带人声样片（Flow Music / Lyria）单独分组对比，若选中其旋律须先还原为同音色代唱 MIDI 再复核。
3. **无损锁定防误改（禁止目测放行）**：局部改轨前必须先落盘唯一契约 `specs/locks-v1.yaml`（默认拒绝策略）与 `specs/lyric-map-v1.yaml`，并在 `candidates/vN/` 产出新版本，严禁覆盖基线。校验器仅使用 `mido` 读原始整数 tick（禁用 `pretty_midi`），`note_on(vel=0)` 等价 `note_off`，同音高重叠 FIFO 配对，跨 TPQ 用精确分数拍归一化。**若校验脚本尚未落地或未实际执行，必须汇报 `BLOCKED`，严禁模型目测宣布 `PASS`。**
4. **版本晋升与动态保留**：所有试验版本始终保存在 `candidates/vN/` 且永不删除；只有用户明确确认选定后，才将定稿版本复制到 `midi/vN.mid` 与 `renders/vN.wav` 并更新 `STATUS.md`。局部改轨（如 `v2`）须同时交付**响度匹配版**与**原始动态响度版**，防止响度拉齐抹平段落力量感。
5. **证据诚实标注与双机护栏**：所有验收报告显式标注实际依据（`Native Audio` / `DSP Analysis` / `MIDI Analysis` / `Visual Analysis` / `Text Only`）。工作流代码走 GitHub，私人作品走 Google Drive（设为离线可用/镜像模式），绝不同时用两个同步工具管同一目录；Mac 上 `.logicx` 仅在本地非同步目录编辑，整合素材并关闭 Logic 后再打 `.zip` 备份进云盘。

## 执行步骤

### 0. 核对项目状态与本机环境（M1）

1. 检查 `MUSIC_STUDIO_HOME` 是否存在已有歌曲目录：
   - 若已有歌曲：先按顺序读取 `STATUS.md` → `DECISIONS.md` → `NEXT.md`，核对实际文件与记录是否一致，先向用户简述当前基线、锁定项与下一步，再继续工作。
   - 若尚未初始化：仅做只读环境检查（Python、`mido` / `pyloudnorm` / `pyyaml` / `pytest`、FluidSynth、FFmpeg、`MUSIC_STUDIO_SF2`、云盘路径及同步冲突副本），列出可直接运行项与阻塞项，不自动安装付费工具或更改订阅。

### 1. 收词 / 接收素材并建最小目录（M2 起步）

1. 接收最小输入（4～8 句原创歌词、哼唱录音、纯配乐需求或已有 MIDI；情绪/参考歌/人声偏好均可选，缺省时注明假设）。
2. 在 `$MUSIC_STUDIO_HOME/songs/<song-id>/` 下仅建 **首轮最小 5 目录**（`lyrics/`、`specs/`、`candidates/`、`midi/`、`renders/`）+ **3 个状态文件**（复制 `<SKILL_DIR>/templates/` 下的 `STATUS.md`、`DECISIONS.md`、`NEXT.md`）；其余目录按制作阶段用到再建。

### 2. 生成独立候选与盲听选向（M2）

1. 生成两版有明显节奏/轮廓差异的 30～60 秒短副歌 MIDI：A/B 两版**共享同一极简 3～4 轨伴奏骨架**（钢琴柱式和弦 + 贝斯 + 简单鼓），仅主旋律音高与节奏不同，使选定版天然具备伴奏轨衔接后续局部改轨。同时生成逐字对齐稿（`templates/lyric-map.yaml` 格式）并检查音域与换气。
2. 用 FluidSynth + 本机 GM SoundFont 渲染为同音色、`-18 LUFS`（差 ≤ `0.5 LU`）试听 WAV；将来源映射写入 `candidates/blind-map.yaml`，仅向用户展示隐藏来源编号（A / B）。若已启用 M4 跨端接力，按 `<SKILL_DIR>/templates/task-handoff.yaml` 交接。

### 3. 锁定基线与局部改轨校验（M3）

1. 用户选定方向后，将确认版本从 `candidates/` **晋升复制**为基线 `midi/v1.mid` 与 `renders/v1.wav`（原 `candidates/` 保留不删），落盘 `specs/locks-v1.yaml` 与 `specs/lyric-map-v1.yaml`，更新 `STATUS.md` 相对路径并在 `DECISIONS.md` 记录用户原话。
2. 收到自然语言修改反馈（如“最后两句更有力量，主旋律与原词不变”）时：
   - 先核对 `specs/locks-v1.yaml` 中的 `editable` 白名单，新版本输出至 `candidates/v2/`；
   - 执行 `python <SKILL_DIR>/scripts/verify_lock.py --base midi/v1.mid --candidate candidates/v2/chorus-v2.mid --locks specs/locks-v1.yaml --report specs/lock-diff-v2.md`，脚本退出码为 `0` 且无削波、可一键回退后，同时交付**响度匹配版**与**原始动态响度版**试听（脚本缺失或未执行时回报 `BLOCKED`）。

### 4. 整曲扩写、Logic Pro 交接与人声落地（M5～M8）

1. 旋律确认后扩写全曲结构与标准多轨 MIDI（Format 1，附轨道音色表、速度图与共同时间原点参考 WAV），导入 Mac 端 Logic Pro 时勾选“导入速度信息”，按音色表手动挂接 Studio Piano / Bass / Strings 并将第 10 通道鼓轨挂到 Drum Kit Designer（创作者只需掌握导入、播放、换音色、独奏/静音四项操作）。
2. 人声按需三选一：乐器代唱确认旋律 / Synthesizer V 逐音演唱 / 真人录唱 + Flex Pitch 修音。
3. 阶段定稿前由主控自检，并按需外派另一模型独立复核；暂停或换机前务必更新三件套状态文件并等待云盘同步完成。
