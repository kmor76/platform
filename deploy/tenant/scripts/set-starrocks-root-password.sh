#!/usr/bin/env bash
#
# Установка/смена пароля root в StarRocks тенанта.
#
# Новый пароль берётся из Secret <tenant>-starrocks-root-password (его создаёт
# templates/starrocks-root-password.yaml из common.starrocks.rootPassword).
# Текущий пароль — из STARROCKS_CURRENT_PASSWORD (по умолчанию пусто, т.е.
# root без пароля). Если root уже с новым паролем, скрипт завершается успешно.
#
# Использование:
#   deploy/tenant/scripts/set-starrocks-root-password.sh <tenant> [namespace]
#
# Требуется: kubectl и готовый под FE <tenant>-starrocks-fe-0.
set -euo pipefail

if [[ $# -lt 1 || $# -gt 2 ]]; then
  echo "usage: $0 <tenant> [namespace]" >&2
  exit 2
fi

TENANT="$1"
NS="${2:-$1}"
FE_POD="${TENANT}-starrocks-fe-0"
SECRET="${TENANT}-starrocks-root-password"

if ! command -v kubectl >/dev/null 2>&1; then
  echo "error: kubectl not found in PATH" >&2
  exit 1
fi

NEW_PASSWORD="$(
  kubectl -n "$NS" get secret "$SECRET" -o jsonpath="{.data['password']}" | base64 -d
)"
if [[ -z "$NEW_PASSWORD" ]]; then
  echo "error: Secret $NS/$SECRET has empty password" >&2
  exit 1
fi

CURRENT_PASSWORD="${STARROCKS_CURRENT_PASSWORD:-}"

if ! kubectl -n "$NS" get pod "$FE_POD" >/dev/null 2>&1; then
  echo "error: pod $NS/$FE_POD not found" >&2
  exit 1
fi

mysql_exec() {
  local password="$1"
  local sql="$2"
  if [[ -n "$password" ]]; then
    kubectl -n "$NS" exec "$FE_POD" -- \
      env MYSQL_PWD="$password" \
      mysql -h 127.0.0.1 -P 9030 -u root --skip-column-names --batch -e "$sql"
  else
    kubectl -n "$NS" exec "$FE_POD" -- \
      mysql -h 127.0.0.1 -P 9030 -u root --skip-column-names --batch -e "$sql"
  fi
}

# MySQL-порт FE может быть ещё не готов сразу после старта пода.
SQL_READY=0
for _ in $(seq 1 60); do
  if mysql_exec "$CURRENT_PASSWORD" "SELECT 1" >/dev/null 2>&1; then
    SQL_READY=1
    break
  fi
  if mysql_exec "$NEW_PASSWORD" "SELECT 1" >/dev/null 2>&1; then
    echo "Root password is already set; nothing to do."
    exit 0
  fi
  sleep 5
done

if [[ "$SQL_READY" != "1" ]]; then
  echo "error: cannot connect to FE $NS/$FE_POD with current or new password" >&2
  exit 1
fi

escaped_password="$(printf '%s' "$NEW_PASSWORD" | sed "s/'/''/g")"
mysql_exec "$CURRENT_PASSWORD" "SET PASSWORD = PASSWORD('${escaped_password}')"

if ! mysql_exec "$NEW_PASSWORD" "SELECT 1" >/dev/null 2>&1; then
  echo "error: failed to verify root password after change" >&2
  exit 1
fi

echo "Root password for StarRocks in $NS updated successfully."
