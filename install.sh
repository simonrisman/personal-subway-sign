#!/usr/bin/env bash
# One-time setup on a Raspberry Pi. Safe to run again.
# Run it as the desktop user (the one that logs into the screen), not as root:
#   bash install.sh
set -euo pipefail

if [[ "$(id -u)" -eq 0 ]]; then
  echo "Run this as the desktop user, not as root. Example: bash install.sh"
  exit 1
fi

ROOT="$(cd "$(dirname "$0")" && pwd)"
cd "$ROOT"

if [[ ! -f "$ROOT/app.py" || ! -f "$ROOT/requirements.txt" ]]; then
  echo "install.sh must live in the wall sign project directory."
  exit 1
fi

python3 - << 'PY'
import sys
if sys.version_info < (3, 9):
    sys.exit("Python 3.9 or newer is required. Raspberry Pi OS Bookworm includes 3.11.")
PY

echo "Installing packages (sudo may ask for your password)..."
sudo -v
sudo apt-get update
sudo apt-get install -y \
  python3 \
  python3-venv \
  python3-pip \
  python3-dev \
  build-essential \
  curl \
  ca-certificates \
  unclutter

if ! sudo apt-get install -y chromium; then
  sudo apt-get install -y chromium-browser
fi

if command -v timedatectl >/dev/null 2>&1; then
  sudo timedatectl set-timezone America/New_York || true
fi

# raspi-config: 1 means "no" to "enable screen blanking", so the screen stays on.
if command -v raspi-config >/dev/null 2>&1; then
  sudo raspi-config nonint do_blanking 1 || echo "Could not change screen blanking with raspi-config."
  # Desktop autologin, so the sign appears after a reboot without a password prompt.
  sudo raspi-config nonint do_boot_behaviour B4 || echo "Could not turn on desktop autologin."
fi

if [[ ! -d "$ROOT/.venv" ]]; then
  python3 -m venv "$ROOT/.venv"
fi
PIP_NO_CACHE_DIR=1 "$ROOT/.venv/bin/pip" install --upgrade pip
PIP_NO_CACHE_DIR=1 "$ROOT/.venv/bin/pip" install -r "$ROOT/requirements.txt"

if [[ ! -f "$ROOT/.env" ]]; then
  cp "$ROOT/.env.example" "$ROOT/.env"
  echo "Created .env. Add your Google Maps key, then run: sudo systemctl restart wallsign"
fi
chmod 600 "$ROOT/.env"
chmod +x "$ROOT/kiosk.sh"

sudo tee /etc/systemd/system/wallsign.service >/dev/null <<EOF
[Unit]
Description=Personal subway sign
After=network-online.target
Wants=network-online.target

[Service]
Type=simple
User=$USER
Group=$(id -gn)
WorkingDirectory=$ROOT
Environment=PYTHONUNBUFFERED=1
EnvironmentFile=-$ROOT/.env
ExecStart=$ROOT/.venv/bin/python -u $ROOT/app.py
Restart=always
RestartSec=3

[Install]
WantedBy=multi-user.target
EOF

sudo systemctl daemon-reload
sudo systemctl enable wallsign.service
sudo systemctl restart wallsign.service

upsert_block() {
  local file="$1"
  local body="$2"
  mkdir -p "$(dirname "$file")"
  WALLSIGN_FILE="$file" WALLSIGN_BODY="$body" python3 - << 'PY'
import os
import re
from pathlib import Path

path = Path(os.environ["WALLSIGN_FILE"])
body = os.environ["WALLSIGN_BODY"]
if not body.endswith("\n"):
    body += "\n"
block = "# >>> wallsign kiosk >>>\n" + body + "# <<< wallsign kiosk <<<\n"
text = path.read_text(encoding="utf-8") if path.exists() else ""
pattern = re.compile(r"# >>> wallsign kiosk >>>\n.*?# <<< wallsign kiosk <<<\n?", re.S)
if pattern.search(text):
    text = pattern.sub(block, text, count=1)
else:
    if text and not text.endswith("\n"):
        text += "\n"
    text += block
path.write_text(text, encoding="utf-8")
PY
}

detect_session() {
  if pgrep -x labwc >/dev/null 2>&1; then
    echo labwc
    return
  fi
  if pgrep -x wayfire >/dev/null 2>&1; then
    echo wayfire
    return
  fi
  if pgrep -x lxsession >/dev/null 2>&1; then
    echo lxde
    return
  fi
  local name=""
  if [[ -f /etc/lightdm/lightdm.conf ]]; then
    name="$(grep -E '^(autologin-session|user-session)=' /etc/lightdm/lightdm.conf | tail -n 1 | cut -d= -f2- | tr -d ' "' || true)"
  fi
  case "$name" in
    *labwc*) echo labwc; return ;;
    *wayfire*) echo wayfire; return ;;
    *LXDE*|*lxde*|*X11*|*x11*) echo lxde; return ;;
  esac
  if [[ -d /etc/xdg/labwc ]] || command -v labwc >/dev/null 2>&1; then
    echo labwc
    return
  fi
  if command -v wayfire >/dev/null 2>&1; then
    echo wayfire
    return
  fi
  echo lxde
}

SESSION="$(detect_session)"
echo "Desktop session: $SESSION"

case "$SESSION" in
  labwc)
    LINE="${ROOT}/kiosk.sh &"
    if [[ -x /usr/bin/lwrespawn ]]; then
      LINE="/usr/bin/lwrespawn ${ROOT}/kiosk.sh &"
    fi
    upsert_block "$HOME/.config/labwc/autostart" "$LINE"
    if [[ -f "$HOME/.config/labwc/autostart" ]]; then
      sed -i '/swayidle/d' "$HOME/.config/labwc/autostart"
    fi
    if [[ -f /etc/xdg/labwc-greeter/autostart ]]; then
      sudo sed -i '/swayidle/d' /etc/xdg/labwc-greeter/autostart || true
    fi
    ;;
  wayfire)
    WALLSIGN_FILE="$HOME/.config/wayfire.ini" WALLSIGN_KIOSK="$ROOT/kiosk.sh" python3 - << 'PY'
import os
import re
from pathlib import Path

path = Path(os.environ["WALLSIGN_FILE"])
kiosk = os.environ["WALLSIGN_KIOSK"]
path.parent.mkdir(parents=True, exist_ok=True)
text = path.read_text(encoding="utf-8") if path.exists() else ""
if re.search(r"(?m)^wallsign\s*=", text):
    text = re.sub(r"(?m)^wallsign\s*=.*$", f"wallsign = {kiosk}", text)
else:
    if text and not text.endswith("\n"):
        text += "\n"
    if "[autostart]" not in text:
        text += "\n[autostart]\n"
    text += f"wallsign = {kiosk}\n"
if re.search(r"(?m)^dpms_timeout\s*=", text):
    text = re.sub(r"(?m)^dpms_timeout\s*=.*$", "dpms_timeout=-1", text)
else:
    if "[idle]" not in text:
        text += "\n[idle]\n"
    text += "dpms_timeout=-1\n"
path.write_text(text, encoding="utf-8")
PY
    ;;
  lxde)
    LX_DIR="$HOME/.config/lxsession/LXDE-pi"
    mkdir -p "$LX_DIR"
    LX_FILE="$LX_DIR/autostart"
    if [[ ! -f "$LX_FILE" ]]; then
      if [[ -f /etc/xdg/lxsession/LXDE-pi/autostart ]]; then
        grep -v -E 'xscreensaver|wallsign' /etc/xdg/lxsession/LXDE-pi/autostart > "$LX_FILE" || true
      else
        printf '%s\n' '@lxpanel --profile LXDE-pi' '@pcmanfm --desktop --profile LXDE-pi' > "$LX_FILE"
      fi
    fi
    upsert_block "$LX_FILE" "$(printf '%s\n' \
      '@xset s off' \
      '@xset s noblank' \
      '@xset -dpms' \
      '@unclutter -idle 0 -root' \
      "@${ROOT}/kiosk.sh")"
    ;;
esac

echo
echo "The wall sign service is enabled and running."
echo "Desktop autostart: $SESSION"
echo "Reboot so Chromium opens full screen: sudo reboot"
echo
echo "After reboot, the monitor should show the sign."
echo "From another computer on the same Wi-Fi: http://<pi-ip>:8080/"
echo "Logs: journalctl -u wallsign -f"
if ! grep -q '^GOOGLE_MAPS_API_KEY=.\+' "$ROOT/.env" 2>/dev/null; then
  echo
  echo "GOOGLE_MAPS_API_KEY is still empty. The subway board works without it."
  echo "Add the key to $ROOT/.env, then: sudo systemctl restart wallsign"
fi
