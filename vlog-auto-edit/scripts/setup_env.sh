#!/usr/bin/env bash
# 一键初始化 vlog-auto-edit 的本地隔离运行环境（Apple Silicon macOS，零 sudo、免 Homebrew 依赖）
# 默认工作区：VLOG_HOME="${VLOG_HOME:-$HOME/vlog-studio}"
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
SKILL_DIR="$(cd "$SCRIPT_DIR/.." && pwd)"
VLOG_HOME="${VLOG_HOME:-$HOME/vlog-studio}"
SKIP_FONT=0

for arg in "$@"; do
  case "$arg" in
    --skip-font) SKIP_FONT=1 ;;
    -h|--help)
      echo "用法: VLOG_HOME=~/vlog-studio bash $0 [--skip-font]"
      exit 0
      ;;
  esac
done

echo "==> 初始化 Vlog Studio 运行环境: $VLOG_HOME"
mkdir -p "$VLOG_HOME"/{assets/fonts,assets/samples,assets/tts_cache,bgm,luts,projects,.tools}

# 1. 确保 uv 可用（用于安装 Python 3.12 与 .venv 依赖）
export PATH="$HOME/.local/bin:$PATH"
if ! command -v uv >/dev/null 2>&1; then
  echo "==> 未检测到 uv，正在免 sudo 安装到 ~/.local/bin ..."
  curl -LsSf https://astral.sh/uv/install.sh | sh
fi

# 2. 用 micromamba 隔离安装 arm64 FFmpeg + MoltenVK + ExifTool
ENV_DIR="$VLOG_HOME/.tools/env"
if [ ! -x "$ENV_DIR/bin/ffmpeg" ] || [ ! -x "$ENV_DIR/bin/exiftool" ]; then
  MM_BIN="$VLOG_HOME/.tools/micromamba"
  if [ ! -x "$MM_BIN" ]; then
    echo "==> 下载 micromamba (osx-arm64) ..."
    curl -Ls https://micro.mamba.pm/api/micromamba/osx-arm64/latest | tar -xvj -C "$VLOG_HOME/.tools" --strip-components=1 bin/micromamba
    chmod +x "$MM_BIN"
  fi
  echo "==> 在 $ENV_DIR 隔离安装 ffmpeg / moltenvk / exiftool ..."
  "$MM_BIN" create -y -p "$ENV_DIR" -c conda-forge ffmpeg moltenvk exiftool
else
  echo "==> 已检测到隔离工具链: $ENV_DIR/bin/ffmpeg"
fi

# 3. 同步 Python 3.12 虚拟环境依赖
cp -f "$SKILL_DIR/pyproject.toml" "$VLOG_HOME/pyproject.toml"
echo "==> 同步 Python 3.12 依赖到 $VLOG_HOME/.venv ..."
(cd "$VLOG_HOME" && uv sync --python 3.12 --no-install-project)

# 4. 下载开源中文字体（霞鹜文楷，OFL 协议，用于日系纸感画册与 ASS 字幕）
FONT_PATH="$VLOG_HOME/assets/fonts/LXGWWenKai-Regular.ttf"
if [ "$SKIP_FONT" -eq 0 ] && [ ! -f "$FONT_PATH" ]; then
  echo "==> 下载霞鹜文楷字体到 $FONT_PATH ..."
  curl -LsSf -o "$FONT_PATH" \
    "https://github.com/lxgw/LxgwWenKai/releases/download/v1.510/LXGWWenKai-Regular.ttf" || \
    echo "警告：字体下载失败，可稍后手动放入 $FONT_PATH（缺失时脚本会自动回退系统默认字体）。"
fi

echo ""
echo "初始化完成！请运行以下两条命令验证环境："
echo "  source \"$SKILL_DIR/scripts/env.sh\""
echo "  python \"$SKILL_DIR/scripts/run_pipeline.py\" --help"
