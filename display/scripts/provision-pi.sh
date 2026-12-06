#!/usr/bin/env sh
set -eu

SCRIPT_DIR=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
ROOT_DIR=$(CDPATH= cd -- "$SCRIPT_DIR/.." && pwd)
APP_DIR=${APP_DIR:-/opt/net-probe-display}
SERVICE_NAME=${SERVICE_NAME:-net-probe-display}
ENV_FILE=${ENV_FILE:-/etc/default/net-probe-display}
SERVICE_FILE=${SERVICE_FILE:-/etc/systemd/system/net-probe-display.service}
SYSTEMD_TEMPLATE=${SYSTEMD_TEMPLATE:-$ROOT_DIR/systemd/net-probe-display.service}

if [ "$(id -u)" -ne 0 ]; then
  echo "run this script with sudo" >&2
  exit 1
fi

apt-get update
apt-get install -y python3 python3-venv python3-pip python3-pil python3-numpy curl ca-certificates rsync

if ! id net-probe-display >/dev/null 2>&1; then
  useradd --system --home "$APP_DIR" --shell /usr/sbin/nologin net-probe-display
fi
if getent group i2c >/dev/null 2>&1; then
  usermod -aG i2c net-probe-display
fi

install -d -o net-probe-display -g net-probe-display "$APP_DIR"
rsync -a --delete \
  --exclude '.git/' \
  --exclude '.venv/' \
  --exclude '__pycache__/' \
  --exclude '.DS_Store' \
  "$ROOT_DIR"/ "$APP_DIR"/

python3 -m venv "$APP_DIR/.venv"
"$APP_DIR/.venv/bin/pip" install --upgrade pip
"$APP_DIR/.venv/bin/pip" install -r "$APP_DIR/requirements.txt"

if [ ! -f "$ENV_FILE" ]; then
  install -m 0640 -o root -g net-probe-display /dev/null "$ENV_FILE"
  {
    echo "# Local metrics endpoint used by the display"
    echo "NET_PROBE_METRICS_URL=http://127.0.0.1:9798/metrics"
    echo "# Try SH1106 first on most small OLED panels"
    echo "DISPLAY_BACKEND=auto"
    echo "DISPLAY_WIDTH=128"
    echo "DISPLAY_HEIGHT=64"
    echo "DISPLAY_ROTATION=0"
    echo "DISPLAY_CONTRAST=255"
    echo "POLL_SECONDS=1"
  } > "$ENV_FILE"
fi

install -m 0644 "$SYSTEMD_TEMPLATE" "$SERVICE_FILE"
systemctl daemon-reload
systemctl enable --now "$SERVICE_NAME"

echo "net-probe-display provisioned at $APP_DIR"
