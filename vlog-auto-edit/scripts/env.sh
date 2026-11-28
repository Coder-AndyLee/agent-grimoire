#!/usr/bin/env bash
# 注入项目隔离的原生 arm64 工具链（ffmpeg / ffprobe / exiftool / uv / Python 3.12）
# 并配置 MoltenVK ICD，使 FFmpeg libplacebo 可在 Apple Silicon GPU 上原生运行 HDR->709 映射。
if [ -n "${ZSH_VERSION:-}" ]; then
  _VLOG_SCRIPT_DIR="$(cd "$(dirname "${(%):-%x}")" && pwd)"
else
  _VLOG_SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
fi

export VLOG_SKILL_DIR="$(cd "$_VLOG_SCRIPT_DIR/.." && pwd)"
if [ -z "${VLOG_HOME:-}" ]; then
  if [ -d "$VLOG_SKILL_DIR/.venv" ] || [ -d "$VLOG_SKILL_DIR/.tools" ]; then
    export VLOG_HOME="$VLOG_SKILL_DIR"
  else
    export VLOG_HOME="$HOME/vlog-studio"
  fi
fi

export PATH="$VLOG_HOME/.tools/env/bin:$VLOG_HOME/.venv/bin:$HOME/.local/bin:$PATH"
if [ -f "$VLOG_HOME/.tools/env/share/vulkan/icd.d/MoltenVK_icd.json" ]; then
  export VK_ICD_FILENAMES="$VLOG_HOME/.tools/env/share/vulkan/icd.d/MoltenVK_icd.json"
  export MVK_CONFIG_LOG_LEVEL="${MVK_CONFIG_LOG_LEVEL:-0}"
fi
