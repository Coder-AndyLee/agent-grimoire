---
name: netease-playlist
description: 结合用户多风格听歌偏好档案推荐歌曲，自动搜索匹配生成网易云音乐歌单供 App 直接播放，并支持回读已生成歌单的红心收藏与删除行为自动校准品味。当用户要求推荐歌曲、把推荐歌曲建成网易云歌单、向已有歌单加歌、回读歌单收藏/喜欢情况更新偏好、根据口头反馈修正偏好，或配置/检查网易云扫码登录时使用。
---

# 网易云音乐个性化推歌与歌单生成

仅推荐时不登录、不建单。同名歌单先确认 ID。写入结果未知时先按 ID 回读歌单，核实后再决定是否补写。不可播、明确错配或版本词不同的条目仅保留为诊断候选，不加入歌单。

所有操作通过同目录自包含脚本 [scripts/netease_playlist.py](scripts/netease_playlist.py) 完成，优先使用 `uv run` 执行（自动解析脚本内联依赖，无需手动建虚拟环境）。

本机数据与 Skill 目录彻底隔离，严禁将个人数据写入 Skill 目录：
- 登录凭证：`~/.config/netease-playlist/session.json`（环境变量 `NETEASE_PLAYLIST_SESSION` 可覆盖，权限 `0600`）
- 多风格偏好档案：`~/.config/netease-playlist/taste_profile.json`（环境变量 `NETEASE_PLAYLIST_PROFILE` 可覆盖，权限 `0600`）

偏好档案采用**两层隔离结构**：
- `global`：跨所有曲风成立的底层共性（如音质/编曲底线、通用避雷）。
- `profiles.<scene>`：按风格或场景独立分桶（如 `cantopop-90s`、`city-pop`、`rnb-chill`、`focus-instrumental`、`workout`），不同曲风互不串味。

## 执行步骤

### 1. 读取偏好档案（推歌或收到反馈时先做）

先查已有分桶或全部档案（`<skill_dir>` 为本 `SKILL.md` 所在目录）：

```bash
uv run "<skill_dir>/scripts/netease_playlist.py" profile list --json
```

若目标风格已存在分桶，按 `--scene` 读取该风格与全局共性（否则直接读取全量 `profile show --json`）：

```bash
uv run "<skill_dir>/scripts/netease_playlist.py" profile show --scene "<scene-key>" --json
```

- **推歌场景**：同时参考 `global` 与对应 `scene_profile`；将 `prefer_tags` / `liked_songs` 作为正向锚点，`avoid_tags` / `disliked_songs` 作为过滤条件，并避开 `history` 中已建单曲目（除非用户明确要求保留）。**严禁把不相关风格分桶的避雷条件套用到新曲风。**
- **收到反馈场景**：判断反馈属于“跨风格共性”还是“某类风格/场景专属”，先执行步骤 2 落盘到对应层级，再给出校准后的结论或新一轮推荐。

**完成标准**：已加载 `global` 与对应风格分桶（或确认尚无历史档案），选曲边界清晰不串味。

### 2. 记录反馈并更新偏好（口头反馈或回读歌单行为时）

- **自动回读歌单收藏与删除校准**（用户要求“读一下上次歌单看我收藏了哪些”或希望从 App 里的红心/删歌自动学习品味）：
  ```bash
  # 先预览分析（自动读取最近一次建单；可用 --playlist-id / --scene / --other-playlist-ids 指定）
  uv run "<skill_dir>/scripts/netease_playlist.py" sync-feedback --json

  # 确认后直接落盘写入对应风格分桶（红心/收藏进其他歌单 -> liked_songs；从歌单手动删除 -> disliked_songs；留存未动 -> 观望不误判）
  uv run "<skill_dir>/scripts/netease_playlist.py" sync-feedback --apply --json
  ```
  自动支持**精确歌曲 ID + 同歌不同专辑版本**双层比对。完成回读后，再结合 `liked`、`removed` 与 `neutral` 提炼风格标签并用下方 `profile update` 补充 `prefer_tags` / `avoid_tags`。
- **更新某风格/场景分桶**（口头反馈或提炼标签后落盘，互不干扰）：
  ```bash
  uv run "<skill_dir>/scripts/netease_playlist.py" profile update \
    --scene "<scene-key>" \
    --label "<可读中文风格名>" \
    --like "歌手A - 歌曲1" "歌手B - 歌曲2" \
    --dislike "歌手C - 歌曲3" \
    --prefer "夜色律动" "流畅弦乐" \
    --avoid "过度煽情苦情" \
    --note "该风格的简短品味总结" \
    --json
  ```
- **更新跨风格全局共性**：省略 `--scene`，直接执行 `profile update --prefer ... --avoid ... --note ... --json`。
- **清理单个分桶**：`profile delete --scene "<scene-key>" --json`。

**完成标准**：脚本返回 `ok: true`，偏好已准确写入对应层级（`global` 或 `profiles.<scene>`）。

### 3. 检查网易云登录态（仅需建单/加歌/查歌单时）

```bash
uv run "<skill_dir>/scripts/netease_playlist.py" status --json
```

- `logged_in: true` → 直接跳到步骤 5。
- 未登录或登录已过期 → 执行步骤 4 引导扫码。

**完成标准**：明确当前账号登录状态。

### 4. 扫码登录（仅未登录且用户授权登录时）

1. 生成二维码并用系统看图器打开：
   ```bash
   uv run "<skill_dir>/scripts/netease_playlist.py" login-start --open --json
   ```
2. 异步启动后台轮询等待手机确认：
   ```bash
   uv run "<skill_dir>/scripts/netease_playlist.py" login-wait --timeout 180 --json
   ```
3. 告知用户用网易云 App 扫码确认；收到 `login-wait` 返回 `ok: true` 后进入步骤 5，若二维码过期（`code: 800`）则重跑 `login-start`。

**完成标准**：`login-wait` 返回 `ok: true` 且账号已生效。

### 5. 生成歌单或追加歌曲

将歌曲整理为 JSON 数组 `[{"title": "歌名", "artist": "歌手"}]`，通过标准输入传给脚本：

- **新建歌单**（默认隐私歌单；用户明确要求公开时加 `--public`；传入 `--scene` 可按风格记录去重历史）：
  ```bash
  uv run "<skill_dir>/scripts/netease_playlist.py" create \
    --name "<贴合主题的歌单名>" \
    --desc "<简短歌单简介>" \
    --scene "<scene-key>" \
    --input - --json <<'EOF'
  [
    {"title": "示例歌曲一", "artist": "示例歌手A"},
    {"title": "示例歌曲二", "artist": "示例歌手B"}
  ]
  EOF
  ```
- **向已有歌单追加**：先用 `playlists --owned-only --json` 查 `playlist_id`，再执行 `add --playlist-id <id> --input - --json`。
- **仅试搜不建单**：对 `create` 追加 `--dry-run`。

**完成标准**：脚本返回 `ok: true`，核对 `added_count`、`unmatched` 与 `warnings`。

### 6. 向用户交付结果

- **建单交付**：给出歌单名、隐私/公开属性、网页链接（`web_url`）、App「我的歌单」播放指引、实际加入数，并明确列出 `warnings`（低置信度/无版权灰歌）或 `unmatched`。
- **偏好更新交付**：说明更新了全局共性还是哪个风格分桶，以及提炼出的正向/避雷变化。

**完成标准**：用户清楚知道结果、任何匹配异常及最新偏好状态。
