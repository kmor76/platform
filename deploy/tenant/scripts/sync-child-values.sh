#!/usr/bin/env bash
#
# Сверка values/values дочерних чартов с default values.yaml нужной версии.
#
# Скрипт НИЧЕГО не перезаписывает: он скачивает чарт указанной версии,
# вырезает из нашего файла значения, пришедшие из upstream, и печатает diff
# «upstream defaults vs наш файл». По диффу видно, какие дефолты изменились в
# новой версии чарта и какие ключи мы переопределяем (LOCAL).
#
# Использование:
#   deploy/tenant/scripts/sync-child-values.sh <chart> <version>
#   deploy/tenant/scripts/sync-child-values.sh jupyterhub 4.4.0
#   deploy/tenant/scripts/sync-child-values.sh oauth2-proxy 10.7.4
#   deploy/tenant/scripts/sync-child-values.sh starrocks 1.11.8
#   deploy/tenant/scripts/sync-child-values.sh cloudbeaver 1.1.8
#
# Требуется: helm в PATH (или запуск через docker-образ alpine/helm).
set -euo pipefail

if [[ $# -ne 2 ]]; then
  echo "usage: $0 <jupyterhub|oauth2-proxy|starrocks|cloudbeaver> <version>" >&2
  exit 2
fi

CHART="$1"
VERSION="$2"

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
CHART_DIR="$(cd "${SCRIPT_DIR}/.." && pwd)"
LOCAL_FILE="${CHART_DIR}/values/${CHART}.yaml"

if [[ ! -f "${LOCAL_FILE}" ]]; then
  echo "error: ${LOCAL_FILE} not found" >&2
  exit 1
fi

WORKDIR="$(mktemp -d)"
trap 'rm -rf "${WORKDIR}"' EXIT

case "${CHART}" in
  jupyterhub)
    UPSTREAM_REPO="https://hub.jupyter.org/helm-chart"
    ;;
  oauth2-proxy)
    UPSTREAM_REPO="https://oauth2-proxy.github.io/manifests"
    ;;
  starrocks)
    UPSTREAM_REPO="https://starrocks.github.io/starrocks-kubernetes-operator"
    ;;
  cloudbeaver)
    UPSTREAM_REPO="https://avistotelecom.github.io/charts/"
    ;;
  *)
    echo "error: unknown chart '${CHART}'" >&2
    exit 2
    ;;
esac

echo "Pulling ${CHART} ${VERSION} from ${UPSTREAM_REPO} ..."
case "${UPSTREAM_REPO}" in
  oci://*)
    helm pull "${UPSTREAM_REPO}" --version "${VERSION}" -d "${WORKDIR}" >/dev/null
    ;;
  *)
    # Обычный helm-репозиторий: добавляем под временным именем и качаем чарт.
    helm repo add child-values-upstream "${UPSTREAM_REPO}" >/dev/null
    helm repo update child-values-upstream >/dev/null
    helm pull child-values-upstream/"${CHART}" --version "${VERSION}" -d "${WORKDIR}" >/dev/null
    helm repo remove child-values-upstream >/dev/null
    ;;
esac
tar -xzf "${WORKDIR}/${CHART}-${VERSION}.tgz" -C "${WORKDIR}"
UPSTREAM_FILE="${WORKDIR}/${CHART}/values.yaml"

echo
echo "=== diff: upstream ${CHART} ${VERSION} values.yaml  vs  values/${CHART}.yaml ==="
echo "(слева — upstream defaults, справа — наш файл; '>' = наши правки/LOCAL)"
echo

diff -U2 "${UPSTREAM_FILE}" "${LOCAL_FILE}" || true

echo
echo "Готово. Файл values/${CHART}.yaml не изменён."
echo "Перенесите нужные изменения из upstream вручную (комментарии 'LOCAL:' — наши правки)."
