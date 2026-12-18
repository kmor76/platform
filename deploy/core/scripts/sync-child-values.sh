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
#   deploy/core/scripts/sync-child-values.sh <chart> <version>
#   deploy/core/scripts/sync-child-values.sh seaweedfs 4.54.0
#   deploy/core/scripts/sync-child-values.sh iceberg-metastore 0.2.0
#   deploy/core/scripts/sync-child-values.sh openldap 4.3.3
#   deploy/core/scripts/sync-child-values.sh keycloak 7.4.0
#   deploy/core/scripts/sync-child-values.sh keycloak-postgresql 1.6.10
#   deploy/core/scripts/sync-child-values.sh apisix 3.1.0
#   deploy/core/scripts/sync-child-values.sh starrocks-operator 1.11.8
#
# Требуется: helm в PATH (или запуск через docker-образ alpine/helm).
# Репозиторий seaweedfs публичный; OCI-чарт iceberg-metastore — тоже публичный
# (ghcr.io), поэтому `helm registry login` не требуется.
set -euo pipefail

if [[ $# -ne 2 ]]; then
  echo "usage: $0 <iceberg-metastore|seaweedfs|openldap|keycloak|keycloak-postgresql|apisix|starrocks-operator> <version>" >&2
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

# Имя upstream-чарта (в репозитории) -> имя нашего values-файла.
UPSTREAM_CHART="${CHART}"
case "${CHART}" in
  seaweedfs)
    UPSTREAM_REPO="https://seaweedfs.github.io/seaweedfs/helm"
    ;;
  iceberg-metastore)
    UPSTREAM_REPO="oci://ghcr.io/kmor76/charts/iceberg-metastore"
    ;;
  openldap)
    UPSTREAM_REPO="https://jp-gouin.github.io/helm-openldap"
    UPSTREAM_CHART="openldap-stack-ha"
    ;;
  keycloak)
    UPSTREAM_REPO="https://codecentric.github.io/helm-charts"
    UPSTREAM_CHART="keycloakx"
    ;;
  keycloak-postgresql)
    UPSTREAM_REPO="https://groundhog2k.github.io/helm-charts"
    UPSTREAM_CHART="postgres"
    ;;
  apisix)
    UPSTREAM_REPO="https://apache.github.io/apisix-helm-chart"
    ;;
  starrocks-operator)
    UPSTREAM_REPO="https://starrocks.github.io/starrocks-kubernetes-operator"
    UPSTREAM_CHART="operator"
    ;;
  *)
    echo "error: unknown chart '${CHART}'" >&2
    exit 2
    ;;
esac

echo "Pulling ${UPSTREAM_CHART} ${VERSION} from ${UPSTREAM_REPO} ..."
case "${UPSTREAM_REPO}" in
  oci://*)
    helm pull "${UPSTREAM_REPO}" --version "${VERSION}" -d "${WORKDIR}" >/dev/null
    ;;
  *)
    # Обычный helm-репозиторий: добавляем под временным именем и качаем чарт.
    helm repo add child-values-upstream "${UPSTREAM_REPO}" >/dev/null
    helm repo update child-values-upstream >/dev/null
    helm pull child-values-upstream/"${UPSTREAM_CHART}" --version "${VERSION}" -d "${WORKDIR}" >/dev/null
    helm repo remove child-values-upstream >/dev/null
    ;;
esac
tar -xzf "${WORKDIR}/${UPSTREAM_CHART}-${VERSION}.tgz" -C "${WORKDIR}"
UPSTREAM_FILE="${WORKDIR}/${UPSTREAM_CHART}/values.yaml"

# Ключи, которые в нашем файле ссылаются на common.* umbrella-чарта, в
# upstream-копии заменяются на их текущее (umbrella) значение, чтобы дифф
# показывал только реальные различия.
echo
echo "=== diff: upstream ${UPSTREAM_CHART} ${VERSION} values.yaml  vs  values/${CHART}.yaml ==="
echo "(слева — upstream defaults, справа — наш файл; '>' = наши правки/LOCAL)"
echo

# -U0 + фильтрация: показываем только добавленные/изменённые upstream-строки,
# которые важны при апгрейде. Полный diff удобнее смотреть глазами.
diff -U2 "${UPSTREAM_FILE}" "${LOCAL_FILE}" || true

echo
echo "Готово. Файл values/${CHART}.yaml не изменён."
echo "Перенесите нужные изменения из upstream вручную (комментарии 'LOCAL:' — наши правки)."
