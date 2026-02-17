#!/usr/bin/env bash
set -euo pipefail

# Start a dedicated Google Chrome instance that exposes CDP on 127.0.0.1:<port>.
# This avoids Playwright MCP/extension flakiness by letting twitter_poster.py use
# playwright.chromium.connect_over_cdp().
#
# Notes:
# - Use a separate user-data-dir so we don't conflict with your main Chrome profile.
# - Optional bootstrap: copy minimal state (cookies + prefs) from main Chrome "Default"
#   profile to reduce re-login friction.

usage() {
  cat <<'EOF'
Usage:
  start_cdp_chrome.sh [--port 9222] [--addr 127.0.0.1] [--profile-dir <dir>] [--bootstrap]

Env (optional):
  CHROME_USER_DATA_MAIN: main Chrome user-data root
EOF
}

PORT="${CDP_PORT:-9222}"
ADDR="${CDP_ADDR:-127.0.0.1}"
ROOT_MAIN="${CHROME_USER_DATA_MAIN:-$HOME/Library/Application Support/Google/Chrome}"
ROOT_CDP="${CHROME_USER_DATA_CDP:-$HOME/Library/Application Support/Google/Chrome-CodexCDP}"
BOOTSTRAP="0"

while [ "${1:-}" != "" ]; do
  case "$1" in
    --port) PORT="$2"; shift 2 ;;
    --addr) ADDR="$2"; shift 2 ;;
    --profile-dir) ROOT_CDP="$2"; shift 2 ;;
    --bootstrap) BOOTSTRAP="1"; shift ;;
    -h|--help) usage; exit 0 ;;
    *) echo "Unknown arg: $1" >&2; usage; exit 2 ;;
  esac
done

if lsof -nP -iTCP:"$PORT" -sTCP:LISTEN >/dev/null 2>&1; then
  echo "CDP already listening on ${ADDR}:${PORT}"
  exit 0
fi

mkdir -p "$ROOT_CDP/Default"

if [ "$BOOTSTRAP" = "1" ]; then
  if [ ! -f "$ROOT_CDP/Local State" ] && [ -f "$ROOT_MAIN/Local State" ]; then
    cp -a "$ROOT_MAIN/Local State" "$ROOT_CDP/Local State"
  fi

  SRC_DEF="$ROOT_MAIN/Default"
  if [ -d "$SRC_DEF" ]; then
    for p in "Cookies" "Cookies-journal" "Preferences" "Secure Preferences"; do
      if [ ! -e "$ROOT_CDP/Default/$p" ] && [ -e "$SRC_DEF/$p" ]; then
        cp -a "$SRC_DEF/$p" "$ROOT_CDP/Default/$p"
      fi
    done
  fi
fi

open -na "Google Chrome" --args \
  --remote-debugging-address="$ADDR" \
  --remote-debugging-port="$PORT" \
  --user-data-dir="$ROOT_CDP" \
  --no-first-run \
  --no-default-browser-check \
  >/dev/null 2>&1 &

for _ in $(seq 1 60); do
  if lsof -nP -iTCP:"$PORT" -sTCP:LISTEN >/dev/null 2>&1; then
    echo "CDP up: ${ADDR}:${PORT}"
    exit 0
  fi
  sleep 0.25
done

echo "CDP failed to start on ${ADDR}:${PORT}" >&2
exit 1
