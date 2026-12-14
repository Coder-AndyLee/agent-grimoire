#!/usr/bin/env bash
set -euo pipefail

PORT="${CHROME_AGENT_PORT:-9222}"
PROFILE_DIR="${CHROME_AGENT_PROFILE:-$HOME/.chrome-agent-profile}"
CHROME_BIN="/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"

if ! [[ "$PORT" =~ ^[0-9]+$ ]] || [ "$PORT" -lt 1024 ] || [ "$PORT" -gt 65535 ]; then
  echo "Invalid CHROME_AGENT_PORT: $PORT" >&2
  exit 1
fi

if [ ! -x "$CHROME_BIN" ]; then
  echo "Google Chrome not found at: $CHROME_BIN" >&2
  exit 1
fi

if curl -fsS --max-time 1 "http://127.0.0.1:${PORT}/json/version" >/tmp/chrome-agent-ver.json 2>/dev/null; then
  BROWSER=$(python3 -c 'import json; print(json.load(open("/tmp/chrome-agent-ver.json")).get("Browser","Chrome"))' 2>/dev/null || echo "Chrome")
  rm -f /tmp/chrome-agent-ver.json
  echo "Chrome 分身已在运行: http://127.0.0.1:${PORT} ($BROWSER)"
  echo "档案目录: $PROFILE_DIR"
  exit 0
fi
rm -f /tmp/chrome-agent-ver.json

mkdir -p "$PROFILE_DIR"

ARGS=(
  "--user-data-dir=${PROFILE_DIR}"
  "--remote-debugging-address=127.0.0.1"
  "--remote-debugging-port=${PORT}"
  "--no-first-run"
  "--no-default-browser-check"
)

if [ "$#" -gt 0 ]; then
  ARGS+=("$@")
fi

IS_HEADLESS=0
for arg in "$@"; do
  case "$arg" in
    --headless|--headless=*) IS_HEADLESS=1 ;;
  esac
done

if [ "$IS_HEADLESS" -eq 1 ]; then
  nohup "$CHROME_BIN" "${ARGS[@]}" >/dev/null 2>&1 &
else
  open -na "/Applications/Google Chrome.app" --args "${ARGS[@]}"
fi

for _ in $(seq 1 25); do
  if curl -fsS --max-time 1 "http://127.0.0.1:${PORT}/json/version" >/tmp/chrome-agent-ver.json 2>/dev/null; then
    BROWSER=$(python3 -c 'import json; print(json.load(open("/tmp/chrome-agent-ver.json")).get("Browser","Chrome"))' 2>/dev/null || echo "Chrome")
    rm -f /tmp/chrome-agent-ver.json
    echo "Chrome 分身已启动: http://127.0.0.1:${PORT} ($BROWSER)"
    echo "档案目录: $PROFILE_DIR"
    exit 0
  fi
  sleep 0.2
done

rm -f /tmp/chrome-agent-ver.json
echo "启动超时：未能连接到 http://127.0.0.1:${PORT}，请检查端口占用或 Chrome 状态。" >&2
exit 1
