#!/usr/bin/env bash
#
# Инициализация shared-data хранилища StarRocks (storage volume) для тенанта.
#
# В режиме common.starrocks.mode=shared-data StarRocks хранит внутренние
# таблицы в общем S3 (SeaweedFS), а CN — stateless. После синка кластера нужно
# создать storage volume в FE и сделать его DEFAULT. Скрипт идемпотентен:
# если volume уже есть, повторно CREATE не выполняет.
#
# Параметры S3 берутся из Secret <name>-starrocks-s3, который создаёт
# tenant-onboarding-manager в core (технический IAM-пользователь
# <name>-starrocks + ключ; параметры endpoint/region/bucket/path — из
# аннотаций Namespace tenant.platform/starrocks-s3-*).
#
# Использование:
#   deploy/tenant/scripts/init-starrocks-shared-data.sh <tenant> [namespace]
#
#   <tenant>    common.name тенанта (по умолчанию namespace = <tenant>)
#   [namespace] namespace тенанта, если отличается от <tenant>
#
# Требуется: kubectl с доступом к кластеру и готовый под FE
# <tenant>-starrocks-fe-0. Пароль root, если задан: из Secret
# <tenant>-starrocks-root-password (или STARROCKS_ROOT_PASSWORD).
set -euo pipefail

if [[ $# -lt 1 || $# -gt 2 ]]; then
  echo "usage: $0 <tenant> [namespace]" >&2
  exit 2
fi

TENANT="$1"
NS="${2:-$1}"
CLUSTER="${TENANT}-starrocks"
SECRET="${TENANT}-starrocks-s3"
FE_POD="${CLUSTER}-fe-0"
VOLUME_NAME="starrocks_shared"
ROOT_PASSWORD_SECRET="${TENANT}-starrocks-root-password"

if ! command -v kubectl >/dev/null 2>&1; then
  echo "error: kubectl not found in PATH" >&2
  exit 1
fi

if [[ -z "${STARROCKS_ROOT_PASSWORD:-}" ]] && kubectl -n "$NS" get secret "$ROOT_PASSWORD_SECRET" >/dev/null 2>&1; then
  STARROCKS_ROOT_PASSWORD="$(
    kubectl -n "$NS" get secret "$ROOT_PASSWORD_SECRET" -o jsonpath="{.data['password']}" | base64 -d
  )"
fi

secret_field() {
  kubectl -n "$NS" get secret "$SECRET" -o jsonpath="{.data['$1']}" | base64 -d
}

ENDPOINT="$(secret_field endpoint)"
REGION="$(secret_field region)"
BUCKET="$(secret_field bucket)"
PATH_PREFIX="$(secret_field path)"
ACCESS_KEY="$(secret_field 'access-key')"
SECRET_KEY="$(secret_field 'secret-key')"

if [[ -z "$ENDPOINT" || -z "$BUCKET" || -z "$ACCESS_KEY" || -z "$SECRET_KEY" ]]; then
  echo "error: Secret $NS/$SECRET is missing endpoint/bucket/access-key/secret-key" >&2
  exit 1
fi

LOCATION="s3://${BUCKET}/${PATH_PREFIX%/}/"

# Ждём под FE и готовность MySQL-порта.
echo "Waiting for FE pod $NS/$FE_POD ..."
for _ in $(seq 1 60); do
  if kubectl -n "$NS" get pod "$FE_POD" >/dev/null 2>&1; then
    phase="$(kubectl -n "$NS" get pod "$FE_POD" -o jsonpath='{.status.phase}')"
    ready="$(kubectl -n "$NS" get pod "$FE_POD" -o jsonpath='{range .status.containerStatuses[*]}{.ready} {end}')"
    if [[ "$phase" == "Running" && "$ready" == *true* ]]; then
      break
    fi
  fi
  sleep 5
done

if ! kubectl -n "$NS" get pod "$FE_POD" >/dev/null 2>&1; then
  echo "error: pod $NS/$FE_POD not found" >&2
  exit 1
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

# FE может быть ещё не готов принимать SQL сразу после Ready пода.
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

sql_escape() {
  # Значения подставляются в SQL-строки в двойных кавычках.
  printf '%s' "$1" | sed 's/\\/\\\\/g; s/"/\\"/g'
}

EXISTING="$(mysql_exec "SHOW STORAGE VOLUMES" || true)"
if printf '%s\n' "$EXISTING" | awk '{print $1}' | grep -qx "$VOLUME_NAME"; then
  echo "Storage volume $VOLUME_NAME already exists; skipping CREATE."
else
  echo "Creating storage volume $VOLUME_NAME at $LOCATION ..."
  mysql_exec "CREATE STORAGE VOLUME ${VOLUME_NAME} TYPE = S3 LOCATIONS = (\"$(sql_escape "$LOCATION")\") PROPERTIES (\"aws.s3.endpoint\" = \"$(sql_escape "$ENDPOINT")\", \"aws.s3.region\" = \"$(sql_escape "$REGION")\", \"aws.s3.access_key\" = \"$(sql_escape "$ACCESS_KEY")\", \"aws.s3.secret_key\" = \"$(sql_escape "$SECRET_KEY")\", \"aws.s3.enable_path_style_access\" = \"true\")"
fi

echo "Setting $VOLUME_NAME as DEFAULT STORAGE VOLUME ..."
mysql_exec "SET ${VOLUME_NAME} AS DEFAULT STORAGE VOLUME"

echo
echo "Storage volumes:"
mysql_exec "SHOW STORAGE VOLUMES"
