---
name: music-studio
description: >-
  AI 辅助音乐创作与多轨制作工作流。当用户提供原创歌词、哼唱录音、纯音乐/配乐需求或已有 MIDI 要求作曲、多版盲听选曲、锁定主旋律后局部改轨、输出标准多轨 MIDI 供 Logic Pro 制作、或跨设备接续个人音乐工作室工程时触发。
---

# Music Studio（AI 音乐创作工作流）

创作者只负责灵感、原创歌词、试听反馈和审美定稿；Agent 负责将自然语言转化为可执行的作曲、编曲、盲听渲染、无损锁定校验与交接文档。

完整设计规格、双模型分工边界与验收标准以 [references/design-spec.md](references/design-spec.md) 为单一真相源；历史调研与选型论证见 [references/codex-context.md](references/codex-context.md)。下文 `<SKILL_DIR>` 指本 `SKILL.md` 所在目录，私人作品库根目录由环境变量 `MUSIC_STUDIO_HOME`（或本机 `~/.config/music-studio/local.json`）指定，严禁将私人作品写入本技能或公开仓库目录。

## 核心硬约束

1. **原稿保护**：原词单独保存于 `lyrics/original.md`，先检查中文四声、词义重音、多音字与换气，优先调旋律与节奏；确需改词须列原句、建议与理由，经用户确认后才写新稿。
2. **盲听防干扰**：旋律候选必须使用相同代唱音色、隐藏来源编号并匹配 Integrated LUFS（目标约 `-16 LUFS`，候选差值 ≤ `1.5 LUFS`）；带人声样片（Flow Music / Lyria）单独分组对比，若选中其旋律须先还原为同音色代唱 MIDI 再复核。
3. **无损锁定防误改**：局部改轨前先声明 `base_version`、`locked` 与 `editable`，另存新版本，严禁覆盖基线；校验时间归一化必须无损（无法整除时用精确分数拍，禁止量化舍入），受保护 MIDI 事件差异严格为 `0`，必检项未检不得返回 `PASS`。
4. **证据诚实标注**：所有验收报告显式标注实际依据（`Native Audio` / `DSP Analysis` / `MIDI Analysis` / `Visual Analysis` / `Text Only`），不拿估算 MIDI、算法分离轨或可导入素材冒充原生分轨、人声成品或原生 Logic 工程。
5. **公私分流与双机护栏**：工作流代码与规矩走 GitHub；私人作品与状态文件走 Google Drive（`MUSIC_STUDIO_HOME`），绝不同时用两个同步工具管同一目录。Mac 上 `.logicx` 须在本地非同步目录编辑，整合素材并关闭 Logic 后再打包备份进云盘。

## 执行步骤

### 0. 核对项目状态与本机环境（M1）

1. 检查 `MUSIC_STUDIO_HOME` 是否存在已有歌曲目录：
   - 若已有歌曲：先按顺序读取 `STATUS.md` → `DECISIONS.md` → `NEXT.md`，核对实际文件与记录是否一致，先向用户简述当前基线、锁定项与下一步，再继续工作。
   - 若尚未初始化：仅做只读环境检查（Python、`mido`/`pretty_midi`、FluidSynth/FFmpeg、`codex` CLI、云盘挂载路径），列出可直接运行项与阻塞项，不自动安装付费工具或更改订阅。

### 1. 收词 / 接收素材并建最小目录（M2 起步）

1. 接收最小输入（4～8 句原创歌词、哼唱录音、纯配乐需求或已有 MIDI；情绪/参考歌/人声偏好均可选，缺省时注明假设）。
2. 在 `$MUSIC_STUDIO_HOME/songs/<song-id>/` 下仅建 **首轮最小 5 目录**（`lyrics/`、`specs/`、`candidates/`、`midi/`、`renders/`）+ **3 个状态文件**（复制 `<SKILL_DIR>/templates/` 下的 `STATUS.md`、`DECISIONS.md`、`NEXT.md`）；其余目录按制作阶段用到再建。

### 2. 生成独立候选与盲听选向（M2）

1. 默认由主控生成两版有明显节奏/轮廓差异的 30～60 秒短副歌 MIDI 与同音色响度匹配 WAV；若已配置并启用 Codex 跨端接力（M4），可让两端互不看初稿各交一版（按 `<SKILL_DIR>/templates/task-handoff.yaml` 交接）。
2. 将候选与来源映射写入 `candidates/blind-map.yaml`，仅向用户展示隐藏来源的编号（A / B）供试听选择。

### 3. 锁定基线与局部改轨校验（M3）

1. 用户选定方向后，落盘基线 `midi/v1.mid` 与 `renders/v1.wav`，在 `STATUS.md` 写入相对路径，在 `DECISIONS.md` 记录用户原话与锁定范围。
2. 收到自然语言修改反馈（如“最后两句更有力量，主旋律与原词不变”）时：
   - 仅修改 `editable` 授权段落与轨道，另存新版本（如 `candidates/v2/` 或 `v2`）；
   - 执行旋律锁定无损校验并输出 `specs/lock-diff-<version>.md`，确认 `PASS` 且新旧版均可正常解码、无削波、可一键回退后再交付试听。

### 4. 整曲扩写、Logic Pro 交接与人声落地（M5～M8）

1. 旋律确认后扩写全曲结构与多轨 MIDI（Format 1，附轨道音色表、速度图与共同时间原点的参考 WAV），供 Mac 端 Logic Pro 挂载真实音源（用户只需掌握导入、播放、换音色、独奏/静音四项操作）。
2. 人声按需三选一：乐器代唱确认旋律 / Synthesizer V 逐音演唱 / 真人录唱 + Flex Pitch 修音。
3. 阶段定稿前由主控自检，并按需外派另一模型独立复核；暂停或换机前务必更新三件套状态文件并等待云盘同步完成。
