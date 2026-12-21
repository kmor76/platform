#!/usr/bin/env bash
#
# Ручное применение StarRocks LDAP sync SQL для тенанта.
#
# Готовый SQL генерирует tenant-onboarding-manager в core в ConfigMap
# <tenant>-starrocks-ldap-sync (ключ sync.sql). В норме его применяют PostSync
# hook и периодический CronJob tenant-чарта; скрипт — fallback для ручного
# запуска/диагностики.
#
# Использование:
#   deploy/tenant/scripts/sync-starrocks-ldap-users.sh <tenant> [namespace]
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
SYNC_CM="${TENANT}-starrocks-ldap-sync"
ROOT_PASSWORD_SECRET="${TENANT}-starrocks-root-password"

if ! command -v kubectl >/dev/null 2>&1; then
  echo "error: kubectl not found in PATH" >&2
  exit 1
fi

SQL="$(kubectl -n "$NS" get configmap "$SYNC_CM" -o jsonpath="{.data['sync.sql']}" 2>/dev/null || true)"
if [[ -z "$SQL" ]]; then
  echo "error: ConfigMap $NS/$SYNC_CM has no sync.sql (is tenant-onboarding-manager running?)" >&2
  exit 1
fi

if ! kubectl -n "$NS" get pod "$FE_POD" >/dev/null 2>&1; then
  echo "error: pod $NS/$FE_POD not found" >&2
  exit 1
fi

if [[ -z "${STARROCKS_ROOT_PASSWORD:-}" ]] && kubectl -n "$NS" get secret "$ROOT_PASSWORD_SECRET" >/dev/null 2>&1; then
  STARROCKS_ROOT_PASSWORD="$(
    kubectl -n "$NS" get secret "$ROOT_PASSWORD_SECRET" -o jsonpath="{.data['password']}" | base64 -d
  )"
fi

mysql_exec() {
  local sql="$1"
  if [[ -n "${STARROCKS_ROOT_PASSWORD:-}" ]]; then
    kubectl -n "$NS" exec "$FE_POD" -- \
      env MYSQL_PWD="$STARROCKS_ROOT_PASSWORD" \
      mysql -h 127.0.0.1 -P 9030 -u root --skip-column-names --batch -e "$sql"
  else
    kubectl -n "$NS" exec "$FE_POD" -- \
      mysql -h 127.0.0.1 -P 9030 -u root --skip-column-names --batch -e "$sql"
  fi
}

SQL_READY=0
for _ in $(seq 1 60); do
  if mysql_exec "SELECT 1" >/dev/null 2>&1; then
    SQL_READY=1
    break
  fi
  sleep 5
done
if [[ "$SQL_READY" != "1" ]]; then
  echo "error: FE $NS/$FE_POD did not accept SQL connections on :9030" >&2
  exit 1
fi

apply_statement() {
  local stmt="$1"
  local err
  if [[ -n "${STARROCKS_ROOT_PASSWORD:-}" ]]; then
    if err="$(kubectl -n "$NS" exec "$FE_POD" -- \
      env MYSQL_PWD="$STARROCKS_ROOT_PASSWORD" \
      mysql -h 127.0.0.1 -P 9030 -u root --batch -e "$stmt" 2>&1)"; then
      return 0
    fi
  else
    if err="$(kubectl -n "$NS" exec "$FE_POD" -- \
      mysql -h 127.0.0.1 -P 9030 -u root --batch -e "$stmt" 2>&1)"; then
      return 0
    fi
  fi
  if [[ "$stmt" == REVOKE\ * && "$err" == *"There is no such grant defined"* ]]; then
    echo "note: grant already absent, skipping: $stmt"
    return 0
  fi
  local err_lc="${err,,}"
  if [[ "$stmt" == DROP\ USER\ * && ( "$err_lc" == *"not exist"* || "$err_lc" == *"not found"* ) ]]; then
    echo "note: user already absent, skipping: $stmt"
    return 0
  fi
  echo "error: failed to apply SQL statement: $stmt" >&2
  echo "$err" >&2
  return 1
}

while IFS= read -r line || [[ -n "$line" ]]; do
  line="${line%$'\r'}"
  [[ -z "$line" || "$line" == --* ]] && continue
  apply_statement "$line"
done <<< "$SQL"

echo "StarRocks LDAP sync SQL for $NS applied successfully."
