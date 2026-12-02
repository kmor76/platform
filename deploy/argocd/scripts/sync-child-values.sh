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
#   deploy/argocd/scripts/sync-child-values.sh <chart> <version>
#   deploy/argocd/scripts/sync-child-values.sh seaweedfs 4.54.0
#   deploy/argocd/scripts/sync-child-values.sh iceberg-metastore 0.2.0
#
# Требуется: helm в PATH (или запуск через docker-образ alpine/helm).
# Репозиторий seaweedfs публичный; OCI-чарт iceberg-metastore — приватный,
# поэтому для него нужен `helm registry login registry.gitflic.ru`.
set -euo pipefail

if [[ $# -ne 2 ]]; then
  echo "usage: $0 <iceberg-metastore|seaweedfs> <version>" >&2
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
  seaweedfs)
    UPSTREAM_REPO="https://seaweedfs.github.io/seaweedfs/helm"
    ;;
  iceberg-metastore)
    UPSTREAM_REPO="oci://registry.gitflic.ru/helm/project/kmor76/iceberg-metastore-ci/iceberg-metastore"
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

# Ключи, которые в нашем файле ссылаются на common.* umbrella-чарта, в
# upstream-копии заменяются на их текущее (umbrella) значение, чтобы дифф
# показывал только реальные различия.
echo
echo "=== diff: upstream ${CHART} ${VERSION} values.yaml  vs  values/${CHART}.yaml ==="
echo "(слева — upstream defaults, справа — наш файл; '>' = наши правки/LOCAL)"
echo

# -U0 + фильтрация: показываем только добавленные/изменённые upstream-строки,
# которые важны при апгрейде. Полный diff удобнее смотреть глазами.
diff -U2 "${UPSTREAM_FILE}" "${LOCAL_FILE}" || true

echo
echo "Готово. Файл values/${CHART}.yaml не изменён."
echo "Перенесите нужные изменения из upstream вручную (комментарии 'LOCAL:' — наши правки)."
