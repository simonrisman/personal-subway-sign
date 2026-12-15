#!/usr/bin/env bash
# Open Chromium full screen on the wall sign. The desktop autostart calls this.
# It waits for the local server, then restarts Chromium if it exits.
set -u

ROOT="$(cd "$(dirname "$0")" && pwd)"
cd "$ROOT"

PORT=8080
if [[ -x "$ROOT/.venv/bin/python" ]]; then
  PORT="$("$ROOT/.venv/bin/python" -c 'from wallsign.config import load_config; print(load_config().port)' 2>/dev/null || echo 8080)"
fi
URL="http://127.0.0.1:${PORT}/"

CHROME=""
for candidate in chromium-browser chromium google-chrome; do
  if command -v "$candidate" >/dev/null 2>&1; then
    CHROME="$(command -v "$candidate")"
    break
  fi
done
if [[ -z "$CHROME" ]]; then
  echo "wallsign: Chromium is not installed" >&2
  exit 1
fi

PROFILE="${HOME}/.local/share/wallsign/chromium"
mkdir -p "$PROFILE"

while true; do
  for _ in $(seq 1 90); do
    if curl -fsS "${URL}health" >/dev/null 2>&1; then
      break
    fi
    sleep 1
  done

  PREFS="$PROFILE/Default/Preferences"
  if [[ -f "$PREFS" ]]; then
    sed -i 's/"exited_cleanly":false/"exited_cleanly":true/' "$PREFS" || true
    sed -i 's/"exit_type":"Crashed"/"exit_type":"Normal"/' "$PREFS" || true
  fi

  # X11 only. On labwc/Wayland the page CSS hides the pointer.
  if [[ -z "${WAYLAND_DISPLAY:-}" && -n "${DISPLAY:-}" ]] && command -v xset >/dev/null 2>&1; then
    xset s off || true
    xset s noblank || true
    xset -dpms || true
  fi
  if [[ -z "${WAYLAND_DISPLAY:-}" ]] && command -v unclutter >/dev/null 2>&1; then
    if ! pgrep -x unclutter >/dev/null 2>&1; then
      unclutter -idle 0 -root >/dev/null 2>&1 &
      disown || true
    fi
  fi

  ARGS=(
    --kiosk
    --noerrdialogs
    --disable-infobars
    --disable-session-crashed-bubble
    --disable-translate
    --no-first-run
    --disable-sync
    --check-for-update-interval=31536000
    --disable-component-update
    --disable-background-networking
    --disable-extensions
    --disable-gpu
    --disable-dev-shm-usage
    --renderer-process-limit=2
    --password-store=basic
    --user-data-dir="$PROFILE"
    --start-fullscreen
  )
  if [[ -n "${WAYLAND_DISPLAY:-}" ]]; then
    ARGS+=(--ozone-platform=wayland)
  fi

  "$CHROME" "${ARGS[@]}" "$URL" || true
  sleep 2
done
