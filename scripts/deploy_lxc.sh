#!/usr/bin/env bash
set -euo pipefail

PYTHON_BIN="${PYTHON_BIN:-python3}"
SERVICE_NAME="${SERVICE_NAME:-isminerals}"
ENV_FILE="${ENV_FILE:-/etc/isminerals/isminerals.env}"

SERVICE_APP_DIR="$(systemctl show "$SERVICE_NAME" --property=WorkingDirectory --value)"
if [ -z "$SERVICE_APP_DIR" ] || [ ! -f "$SERVICE_APP_DIR/app.py" ]; then
  echo "Comprueba SERVICE_NAME y WorkingDirectory del servicio $SERVICE_NAME." >&2
  exit 1
fi
APP_DIR="${APP_DIR:-$SERVICE_APP_DIR}"
if [ ! "$APP_DIR" -ef "$SERVICE_APP_DIR" ]; then
  echo "El servicio $SERVICE_NAME usa $SERVICE_APP_DIR y el despliegue apunta a $APP_DIR." >&2
  exit 1
fi
echo "Servicio $SERVICE_NAME en $APP_DIR"

VENV_DIR="${VENV_DIR:-${APP_DIR}/.venv}"

cd "$APP_DIR"

git pull --ff-only

if [ -f "$ENV_FILE" ]; then
  set -a
  # shellcheck disable=SC1090
  . "$ENV_FILE"
  set +a
else
  echo "Warning: env file not found at $ENV_FILE; using current shell environment." >&2
fi

if [ ! -d "$VENV_DIR" ]; then
  "$PYTHON_BIN" -m venv "$VENV_DIR"
fi

"$VENV_DIR/bin/python" -m pip install --upgrade pip
"$VENV_DIR/bin/python" -m pip install -r requirements.txt
"$VENV_DIR/bin/python" -m scripts.check_runtime
if [ -n "${DATABASE_URL:-}" ] && [ -d "${UPLOAD_DIR:-/var/lib/isminerals/uploads}" ]; then
  bash "$APP_DIR/scripts/backup_lxc.sh"
fi
"$VENV_DIR/bin/python" -m alembic upgrade head
# Tras la migración el proceso antiguo ya no debe servir código en memoria.
systemctl restart "$SERVICE_NAME"

sleep 3
curl --fail --silent --show-error http://127.0.0.1:8501 >/dev/null

systemctl --no-pager --full status "$SERVICE_NAME"

"$VENV_DIR/bin/python" -m scripts.inventory
