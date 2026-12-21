#!/usr/bin/env bash
set -euo pipefail

# 跨 Agent Skill 安装脚本（兼容 macOS Bash 3.2+ 与 Linux Bash）
# 同时支持两种仓库布局：
#   1) 独立单仓/嵌套布局: <repo>/skills/<skill-name>/SKILL.md
#   2) 合集仓/扁平布局:   <repo>/<skill-name>/SKILL.md
# 特性：
# - 支持 --list 查看仓内可用技能，支持 --skill <name1,name2> 按需单选安装
# - 必须显式指定 --target（支持逗号多选与 all 自动探测），防止静默装到未扫描目录
# - 源码同路径/inode 自毁拦截
# - copy 模式自动写入归属标记文件，--uninstall 仅卸载本仓库装入的目录/软链
# - --force 覆盖用户已有非本仓库目录前自动备份为 .bak-<时间戳>

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "${SCRIPT_DIR}/.." && pwd)"
MARKER_FILE=".skill-packager-origin"

TARGETS_RAW=""
SKILLS_FILTER_RAW=""
MODE="copy"
PROJECT_DIR=""
DRY_RUN=0
FORCE=0
UNINSTALL=0
LIST_ONLY=0

usage() {
  cat <<'EOF'
用法: bash scripts/install.sh --target <targets> [选项]
      bash scripts/install.sh --list

常用选项:
  --list                列出本仓库包含的所有 Skill / 工作流名称并退出
  --target <targets>    安装目标（支持逗号分隔多选，例如 agy,claude）：
                          agy            -> ~/.gemini/config/skills (Antigravity 全局)
                          agents         -> ~/.agents/skills (Codex / 通用共享目录)
                          codex          -> ~/.codex/skills (Codex 本地技能目录)
                          claude         -> ~/.claude/skills (Claude Code 全局)
                          cursor         -> ~/.cursor/skills (Cursor 全局)
                          project        -> <project-dir>/.agents/skills (AGY/Codex/Cursor 单项目)
                          claude-project -> <project-dir>/.claude/skills (Claude Code 单项目)
                          all            -> 自动探测本机已存在的全局 Agent 目录并逐一安装
  --skill <names>       仅安装/卸载指定的 Skill（逗号分隔，例如 foo,bar；省略则处理全部）
  --project-dir <path>  当目标含 project 或 claude-project 时必填（必须为已存在且非本仓库目录）
  --mode <copy|link>    安装模式: copy (默认，解引用复制) 或 link (符号链接，便于 git pull 同步)
  --dry-run             仅预览计划执行的操作，不修改任何文件
  --force               覆盖已存在的同名 Skill（非本仓库目录会先备份为 .bak-<时间戳>）；卸载时强制删除
  --uninstall           安全卸载本仓库在目标目录安装的同名 Skill
  -h, --help            显示帮助信息
EOF
}

require_value() {
  local opt="$1"
  local remaining="$2"
  local val="${3:-}"
  if [[ "${remaining}" -lt 2 || -z "${val}" || "${val}" == -* ]]; then
    echo "错误: 参数 ${opt} 缺少有效取值" >&2
    usage >&2
    exit 2
  fi
}

while [[ $# -gt 0 ]]; do
  case "$1" in
    --target)
      require_value "$1" "$#" "${2:-}"
      TARGETS_RAW="$2"
      shift 2
      ;;
    --skill)
      require_value "$1" "$#" "${2:-}"
      SKILLS_FILTER_RAW="$2"
      shift 2
      ;;
    --project-dir)
      require_value "$1" "$#" "${2:-}"
      PROJECT_DIR="$2"
      shift 2
      ;;
    --mode)
      require_value "$1" "$#" "${2:-}"
      MODE="$2"
      shift 2
      ;;
    --dry-run)
      DRY_RUN=1
      shift
      ;;
    --force)
      FORCE=1
      shift
      ;;
    --uninstall)
      UNINSTALL=1
      shift
      ;;
    --list)
      LIST_ONLY=1
      shift
      ;;
    -h|--help)
      usage
      exit 0
      ;;
    *)
      echo "错误: 未知参数 '$1'" >&2
      usage >&2
      exit 2
      ;;
  esac
done

# 自动识别嵌套布局 (skills/<name>/SKILL.md) 或扁平合集仓布局 (<name>/SKILL.md)
SKILLS_SRC=""
ALL_SKILL_DIRS=()

if [[ -d "${REPO_ROOT}/skills" ]]; then
  for d in "${REPO_ROOT}/skills"/*; do
    if [[ -d "${d}" && -f "${d}/SKILL.md" ]]; then
      ALL_SKILL_DIRS+=("${d}")
    fi
  done
  if [[ ${#ALL_SKILL_DIRS[@]} -gt 0 ]]; then
    SKILLS_SRC="${REPO_ROOT}/skills"
  fi
fi

if [[ -z "${SKILLS_SRC}" ]]; then
  SKILLS_SRC="${REPO_ROOT}"
  for d in "${REPO_ROOT}"/*; do
    [[ -d "${d}" ]] || continue
    base="$(basename "${d}")"
    case "${base}" in
      scripts|rules|mcp|examples|assets|docs|skills)
        continue
        ;;
    esac
    if [[ -f "${d}/SKILL.md" ]]; then
      ALL_SKILL_DIRS+=("${d}")
    fi
  done
fi

if [[ ${LIST_ONLY} -eq 1 ]]; then
  echo "仓库目录: ${REPO_ROOT}"
  if [[ ${#ALL_SKILL_DIRS[@]} -eq 0 ]]; then
    echo "当前仓库尚未收录任何 Skill / 工作流。"
    exit 0
  fi
  echo "可用 Skill / 工作流 (${#ALL_SKILL_DIRS[@]} 个):"
  for d in "${ALL_SKILL_DIRS[@]}"; do
    echo "  - $(basename "${d}")"
  done
  exit 0
fi

if [[ -z "${TARGETS_RAW}" ]]; then
  echo "错误: 请显式指定 --target（例如 --target agy、--target claude、--target agy,claude 或 --target all）" >&2
  usage >&2
  exit 2
fi

if [[ "${MODE}" != "copy" && "${MODE}" != "link" ]]; then
  echo "错误: --mode 仅支持 copy 或 link，当前为 '${MODE}'" >&2
  exit 2
fi

if [[ ${#ALL_SKILL_DIRS[@]} -eq 0 ]]; then
  echo "错误: 在 ${REPO_ROOT} 下未发现任何包含 SKILL.md 的 Skill 目录" >&2
  exit 1
fi

# 按 --skill 过滤（若指定）
SKILL_DIRS=()
if [[ -n "${SKILLS_FILTER_RAW}" ]]; then
  IFS=',' read -r -a FILTER_NAMES <<< "${SKILLS_FILTER_RAW}"
  for req in "${FILTER_NAMES[@]}"; do
    req="${req// /}"
    [[ -z "${req}" ]] && continue
    matched=""
    for d in "${ALL_SKILL_DIRS[@]}"; do
      if [[ "$(basename "${d}")" == "${req}" ]]; then
        matched="${d}"
        break
      fi
    done
    if [[ -z "${matched}" ]]; then
      echo "错误: 仓库中未找到名为 '${req}' 的 Skill（可用 --list 查看全部）" >&2
      exit 2
    fi
    already=0
    if [[ ${#SKILL_DIRS[@]} -gt 0 ]]; then
      for existing in "${SKILL_DIRS[@]}"; do
        if [[ "${existing}" == "${matched}" ]]; then
          already=1
          break
        fi
      done
    fi
    if [[ ${already} -eq 0 ]]; then
      SKILL_DIRS+=("${matched}")
    fi
  done
  if [[ ${#SKILL_DIRS[@]} -eq 0 ]]; then
    echo "错误: --skill 未匹配到任何有效 Skill" >&2
    exit 2
  fi
else
  SKILL_DIRS=("${ALL_SKILL_DIRS[@]}")
fi

# 展开并去重目标列表（兼容 Bash 3.2）
TARGETS=()
add_target_unique() {
  local candidate="$1"
  local existing
  if [[ ${#TARGETS[@]} -gt 0 ]]; then
    for existing in "${TARGETS[@]}"; do
      if [[ "${existing}" == "${candidate}" ]]; then
        return 0
      fi
    done
  fi
  TARGETS+=("${candidate}")
}

IFS=',' read -r -a RAW_LIST <<< "${TARGETS_RAW}"
for t in "${RAW_LIST[@]}"; do
  t="${t// /}"
  [[ -z "${t}" ]] && continue
  if [[ "${t}" == "all" ]]; then
    found_any=0
    if [[ -d "${HOME}/.gemini" ]]; then add_target_unique "agy"; found_any=1; fi
    if [[ -d "${HOME}/.codex" ]]; then add_target_unique "codex"; found_any=1; fi
    if [[ -d "${HOME}/.claude" ]]; then add_target_unique "claude"; found_any=1; fi
    if [[ -d "${HOME}/.cursor" ]]; then add_target_unique "cursor"; found_any=1; fi
    if [[ -d "${HOME}/.agents" || ${found_any} -eq 0 ]]; then
      add_target_unique "agents"
    fi
  else
    case "${t}" in
      agy|agents|codex|claude|cursor|project|claude-project)
        add_target_unique "${t}"
        ;;
      *)
        echo "错误: 不支持的 --target '${t}'（可选: agy|agents|codex|claude|cursor|project|claude-project|all）" >&2
        exit 2
        ;;
    esac
  fi
done

if [[ ${#TARGETS[@]} -eq 0 ]]; then
  echo "错误: 未解析出任何有效安装目标" >&2
  exit 2
fi

# 校验 project / claude-project 参数
RESOLVED_PROJECT_DIR=""
for t in "${TARGETS[@]}"; do
  if [[ "${t}" == "project" || "${t}" == "claude-project" ]]; then
    if [[ -z "${PROJECT_DIR}" ]]; then
      echo "错误: 使用 --target ${t} 时必须通过 --project-dir <已存在项目路径> 指定目标项目" >&2
      exit 2
    fi
    if [[ ! -d "${PROJECT_DIR}" ]]; then
      echo "错误: --project-dir 指定的目录不存在: ${PROJECT_DIR}" >&2
      exit 2
    fi
    RESOLVED_PROJECT_DIR="$(cd "${PROJECT_DIR}" && pwd)"
    if [[ "${RESOLVED_PROJECT_DIR}" == "${REPO_ROOT}" ]]; then
      echo "错误: --project-dir 不能指向当前 Skill 仓库自身: ${REPO_ROOT}" >&2
      exit 2
    fi
  fi
done

resolve_dest_root() {
  case "$1" in
    agy)            echo "${HOME}/.gemini/config/skills" ;;
    agents)         echo "${HOME}/.agents/skills" ;;
    codex)          echo "${HOME}/.codex/skills" ;;
    claude)         echo "${HOME}/.claude/skills" ;;
    cursor)         echo "${HOME}/.cursor/skills" ;;
    project)        echo "${RESOLVED_PROJECT_DIR}/.agents/skills" ;;
    claude-project) echo "${RESOLVED_PROJECT_DIR}/.claude/skills" ;;
  esac
}

run_cmd() {
  if [[ ${DRY_RUN} -eq 1 ]]; then
    echo "[dry-run] $*"
  else
    "$@"
  fi
}

# Store a local ownership hint without copying the home directory into a skill.
# Legacy copies recorded REPO_ROOT verbatim. Keep them uninstallable.
origin_marker() {
  local digest
  if command -v sha256sum >/dev/null 2>&1; then
    digest="$(printf '%s' "${REPO_ROOT}" | sha256sum)" || return 1
  elif command -v shasum >/dev/null 2>&1; then
    digest="$(printf '%s' "${REPO_ROOT}" | shasum -a 256)" || return 1
  else
    echo "需要 sha256sum 或 shasum 才能校验安装来源" >&2
    return 1
  fi
  printf 'v2:%s' "${digest%% *}"
}

is_owned_by_repo() {
  local dst="$1"
  local src="$2"
  if [[ -L "${dst}" ]]; then
    local link_target
    link_target="$(readlink "${dst}" || true)"
    if [[ "${link_target}" == "${src}" || "${link_target}" == "${src}/" ]]; then
      return 0
    fi
    return 1
  fi
  if [[ -d "${dst}" && ! -L "${dst}/${MARKER_FILE}" && -f "${dst}/${MARKER_FILE}" ]]; then
    local recorded
    recorded="$(head -n 1 "${dst}/${MARKER_FILE}" 2>/dev/null || true)"
    local current
    if [[ "${recorded}" == "${REPO_ROOT}" ]]; then
      return 0
    fi
    if current="$(origin_marker)" && [[ "${recorded}" == "${current}" ]]; then
      return 0
    fi
  fi
  return 1
}

echo "仓库目录: ${REPO_ROOT}"
echo "待处理 Skill 数量: ${#SKILL_DIRS[@]}"
echo "执行目标: ${TARGETS[*]}"

if [[ "${MODE}" == "copy" && ${UNINSTALL} -eq 0 ]]; then
  COPY_ORIGIN="$(origin_marker)"
fi

TOTAL_OK=0
TOTAL_SKIPPED=0
TOTAL_BACKED_UP=0
USED_AGENTS_TARGET=0

for target in "${TARGETS[@]}"; do
  DEST_ROOT="$(resolve_dest_root "${target}")"
  if [[ "${target}" == "agents" ]]; then
    USED_AGENTS_TARGET=1
  fi
  echo ""
  echo "--- 目标 [${target}]: ${DEST_ROOT} ---"

  if [[ ${UNINSTALL} -eq 1 ]]; then
    for src in "${SKILL_DIRS[@]}"; do
      name="$(basename "${src}")"
      dst="${DEST_ROOT}/${name}"

      if [[ ! -e "${dst}" && ! -L "${dst}" ]]; then
        echo "跳过(未安装): ${dst}"
        TOTAL_SKIPPED=$((TOTAL_SKIPPED + 1))
        continue
      fi

      if [[ ! -L "${dst}" && -e "${dst}" && "${src}" -ef "${dst}" ]]; then
        echo "拒绝卸载(目标与仓库源码为同一目录): ${dst}" >&2
        TOTAL_SKIPPED=$((TOTAL_SKIPPED + 1))
        continue
      fi

      if is_owned_by_repo "${dst}" "${src}"; then
        echo "卸载(已校验归属): ${dst}"
        run_cmd rm -rf "${dst}"
        TOTAL_OK=$((TOTAL_OK + 1))
      elif [[ ${FORCE} -eq 1 ]]; then
        echo "强制卸载(非本仓库安装标记，已传 --force): ${dst}"
        run_cmd rm -rf "${dst}"
        TOTAL_OK=$((TOTAL_OK + 1))
      else
        echo "跳过(非本仓库安装，防误删；若确认要删请追加 --force): ${dst}"
        TOTAL_SKIPPED=$((TOTAL_SKIPPED + 1))
      fi
    done
    continue
  fi

  run_cmd mkdir -p "${DEST_ROOT}"

  for src in "${SKILL_DIRS[@]}"; do
    name="$(basename "${src}")"
    dst="${DEST_ROOT}/${name}"

    if [[ ! -L "${dst}" && -e "${dst}" && "${src}" -ef "${dst}" ]]; then
      echo "拒绝安装(目标与仓库源码为同一目录): ${dst}" >&2
      TOTAL_SKIPPED=$((TOTAL_SKIPPED + 1))
      continue
    fi

    if [[ -e "${dst}" || -L "${dst}" ]]; then
      if [[ ${FORCE} -ne 1 ]]; then
        echo "跳过(已存在，如需覆盖请加 --force): ${dst}"
        TOTAL_SKIPPED=$((TOTAL_SKIPPED + 1))
        continue
      fi

      if is_owned_by_repo "${dst}" "${src}"; then
        echo "替换旧版本: ${dst}"
        run_cmd rm -rf "${dst}"
      else
        backup="${dst}.bak-$(date +%Y%m%d%H%M%S)"
        while [[ -e "${backup}" || -L "${backup}" ]]; do
          backup="${backup}-next"
        done
        echo "备份已有非本仓库目录或软链: ${dst} -> ${backup}"
        run_cmd mv "${dst}" "${backup}"
        TOTAL_BACKED_UP=$((TOTAL_BACKED_UP + 1))
      fi
    fi

    if [[ "${MODE}" == "link" ]]; then
      echo "软链安装: ${dst} -> ${src}"
      run_cmd ln -s "${src}" "${dst}"
    else
      echo "复制安装: ${src} -> ${dst}"
      run_cmd cp -RL "${src%/}" "${dst}"
      if [[ ${DRY_RUN} -eq 1 ]]; then
        echo "[dry-run] 写入归属标记: ${dst}/${MARKER_FILE}"
      else
        printf '%s\n' "${COPY_ORIGIN}" > "${dst}/${MARKER_FILE}"
      fi
    fi
    TOTAL_OK=$((TOTAL_OK + 1))
  done
done

echo ""
if [[ ${UNINSTALL} -eq 1 ]]; then
  if [[ ${DRY_RUN} -eq 1 ]]; then
    echo "[dry-run] 卸载预览完成: 计划卸载 ${TOTAL_OK} 项，跳过 ${TOTAL_SKIPPED} 项（未改动任何文件）。"
  else
    echo "卸载完成: 已卸载 ${TOTAL_OK} 项，跳过 ${TOTAL_SKIPPED} 项。"
  fi
  exit 0
fi

if [[ ${DRY_RUN} -eq 1 ]]; then
  echo "[dry-run] 安装预览完成: 计划安装 ${TOTAL_OK} 项，跳过 ${TOTAL_SKIPPED} 项，备份 ${TOTAL_BACKED_UP} 项（未改动任何文件）。"
else
  echo "安装完成: 成功 ${TOTAL_OK} 项，跳过 ${TOTAL_SKIPPED} 项，备份 ${TOTAL_BACKED_UP} 项。"
fi

if [[ ${USED_AGENTS_TARGET} -eq 1 && -d "${HOME}/.gemini" ]]; then
  SKILLS_JSON="${HOME}/.gemini/config/skills.json"
  if [[ ! -f "${SKILLS_JSON}" ]]; then
    echo "提示(Antigravity): 检测到本机存在 ~/.gemini，但未找到 ${SKILLS_JSON}。Antigravity 默认不自动扫描 ~/.agents/skills，建议改用 --target agy，或在 ${SKILLS_JSON} 的 entries 中登记 {\"path\": \"~/.agents/skills\"}。"
  elif ! grep -Eq "(${HOME}/\.agents/skills|~/\.agents/skills)" "${SKILLS_JSON}" 2>/dev/null; then
    echo "提示(Antigravity): ${SKILLS_JSON} 中未检测到 ~/.agents/skills，建议将其加入 entries 或改用 --target agy。"
  fi
fi

if [[ -d "${REPO_ROOT}/rules" ]]; then
  echo "提示: 本仓库包含 rules/，脚本不会自动覆盖全局规则，请按 README 指引按需合入。"
fi

if [[ -d "${REPO_ROOT}/mcp" ]]; then
  echo "提示: 本仓库包含 mcp/ 示例配置，请按 README 指引对应客户端手动配置。"
fi

echo "下一步: 新开一轮 Agent 对话，确认目标 Skill 已出现在可用技能列表中（或用 /<skill-name> 唤起测试）。"
