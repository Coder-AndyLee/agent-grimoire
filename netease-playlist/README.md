# netease-playlist

> 结合多风格听歌偏好档案推歌，一键搜索匹配、新建网易云音乐歌单供 App 直接播放，并支持回读歌单红心收藏与删除行为自动校准品味。

[← 返回仓库总目录](../README.md)

## 适用场景

- 让 AI 助手根据你的听歌品味推荐歌曲，并直接生成网易云音乐歌单（默认隐私歌单，打开 App 即可播放）。
- 按不同风格/场景独立维护听歌偏好（`global` 全局共性 + `profiles.<scene>` 分风格分桶，如港风、City Pop、欧美 R&B、运动、专注纯音乐互不串味），收到喜好反馈后持续校准。
- 自动回读已生成歌单在 App 中的**红心收藏**（兼容同歌不同专辑版本）、**收藏进其他自建歌单**与**手动删除**行为，把隐式反馈沉淀为偏好档案。
- 向已有网易云自建歌单追加歌曲，或自动规避伴奏、翻唱、DJ、Remix、Live 与无版权灰歌。

## 前置条件

- 已安装 [uv](https://docs.astral.sh/uv/)（推荐，配合脚本 PEP 723 内联依赖零虚拟环境直接运行），或本机 Python 3.9+ 且已安装 `requests`、`cryptography`、`qrcode`、`pillow`。
- 手机端已安装网易云音乐 App（用于首次扫码登录授权）。
- **隐私与数据隔离**：登录凭证与个人品味档案仅存放在本机 `~/.config/netease-playlist/`（权限 `0600`），可通过环境变量 `NETEASE_PLAYLIST_SESSION` / `NETEASE_PLAYLIST_PROFILE` 覆盖，绝不写入 Skill 目录。

---

## Clone 后如何生效

先克隆所属合集仓库到本地：

```bash
git clone https://github.com/Coder-AndyLee/agent-grimoire.git
cd agent-grimoire
```

### 方式 A：直接让你的 Agent 帮你安装（推荐）

在克隆后的仓库根目录打开你的 Agent（Antigravity、Codex、Claude Code、Cursor 等），直接复制发送：

> 请阅读 `netease-playlist/README.md`，识别你当前所属的 Agent 类型，先用 `bash scripts/install.sh --target <对应目标> --skill netease-playlist --dry-run` 预览安装计划并向我确认目标路径（不要覆盖我已有的同名自定义配置）；我确认后再执行安装，并验证 `netease-playlist` 已生效。

**不想安装、只想临时试用？** 直接发送：

> 请阅读 `netease-playlist/SKILL.md` 并按其中的步骤帮我完成：推荐一组复古 City Pop 并建成我的网易云歌单。

### 方式 B：命令行单独安装本项

```bash
# 1. 先预览（不改文件）
bash scripts/install.sh --target agy --skill netease-playlist --dry-run

# 2. 按你使用的 Agent 执行安装（支持 agy / agents / codex / claude / cursor / project / claude-project / all）
bash scripts/install.sh --target agy --skill netease-playlist
# Claude Code: bash scripts/install.sh --target claude --skill netease-playlist
# Codex:       bash scripts/install.sh --target agents --skill netease-playlist
# Cursor:      bash scripts/install.sh --target cursor --skill netease-playlist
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
cp -RL ./netease-playlist ~/.gemini/config/skills/netease-playlist
```

```powershell
# Windows PowerShell
New-Item -ItemType Directory -Force "$HOME\.agents\skills" | Out-Null
Copy-Item -Recurse -Force ".\netease-playlist" "$HOME\.agents\skills\netease-playlist"
```

</details>

---

## 验证是否生效

新开一轮 Agent 对话，任选一种方式验收：
1. 输入 `/netease-playlist`（或直接点名 `netease-playlist`）。
2. 发送：`请检查你当前可用的 skills 列表，确认 netease-playlist 是否已加载，并简述它的触发条件。`

## 使用示例

### 对话中自然触发
- “推荐一些复古 City Pop，顺便帮我建个网易云歌单”
- “回读一下上次帮我建的歌单，根据我点红心和删掉的歌更新偏好，再推一轮新歌”
- “刚才推的那几首里第 2、4 首很喜欢，记住我在这个风格下的偏好再推一轮”
- “把这几首歌加到我已有的网易云歌单里”

### 命令行直接调用
```bash
# 1. 首次扫码登录（手机网易云 App 扫码确认）
uv run netease-playlist/scripts/netease_playlist.py login --open

# 2. 查看/更新分风格偏好档案（不传 --scene 则更新全局共性）
uv run netease-playlist/scripts/netease_playlist.py profile list --json
uv run netease-playlist/scripts/netease_playlist.py profile update \
  --scene city-pop \
  --label "复古 City Pop" \
  --prefer "夜色律动" "复古合成器" \
  --avoid "过度嘈杂电音" \
  --json

# 3. 搜歌匹配并新建隐私歌单（追加 --dry-run 可仅试搜不建单）
uv run netease-playlist/scripts/netease_playlist.py create \
  --name "深夜都市漫游" \
  --scene city-pop \
  --songs "歌手A - 歌曲1" "歌手B - 歌曲2"

# 4. 回读已生成歌单的红心收藏与手动删除，自动校准偏好档案
uv run netease-playlist/scripts/netease_playlist.py sync-feedback --json
uv run netease-playlist/scripts/netease_playlist.py sync-feedback --apply --json

# 5. 清除本地登录凭证或重置偏好档案
uv run netease-playlist/scripts/netease_playlist.py logout
uv run netease-playlist/scripts/netease_playlist.py profile delete --scene city-pop
```

## 更新与卸载

- **更新**：`git pull` 后，若为 `copy` 模式重跑 `bash scripts/install.sh --target <目标> --skill netease-playlist --force`；`link` 模式拉取即生效。
- **卸载**：`bash scripts/install.sh --target <目标> --skill netease-playlist --uninstall`

## 匹配回执

不可播放的搜索结果只能保留在诊断候选中，不会进入待添加列表。仍需核对同名歌手、翻唱和现场版。推荐请求只输出候选，收到建单或加歌授权后再执行。若写入结果不明，先读回目标列表，按歌曲 ID 核对后再决定。

自动筛选会排除不可播放、歌名或歌手明确不符、请求与候选的版本关键词集合不同的条目。别名也可能携带版本词，Live 和现场等异名可能需要人工复核。相似歌名和部分歌手匹配仍需核对 ID。
