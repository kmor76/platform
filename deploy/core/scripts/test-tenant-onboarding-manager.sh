#!/usr/bin/env bash
# =============================================================================
# Smoke-тест tenant-onboarding-manager.
#
# Создаёт ТЕСТОВЫЙ namespace (имя обязано начинаться с onboardtest или test-),
# ставит лейбл tenant.platform/tenant=true, запускает один Job из CronJob и
# проверяет, что менеджер довёл онбординг до tenant.platform/onboarding-status
# = ready.
#
# Использование:
#   CORE_NAMESPACE=core TENANT=onboardtest \
#     ./deploy/core/scripts/test-tenant-onboarding-manager.sh
#
# Опциональная очистка созданных тестовых ресурсов (LDAP/S3/IAM/Iceberg):
#   CLEANUP=yes ... ./deploy/core/scripts/test-tenant-onboarding-manager.sh
#
# Для cleanup нужны aws (S3/IAM), kubectl exec в OpenLDAP (ldapdelete) и curl.
# Скрипт НЕ является production offboarding: он удаляет только тестовый tenant.
# =============================================================================
set -euo pipefail

CORE_NAMESPACE="${CORE_NAMESPACE:-core}"
CRONJOB="${CRONJOB:-${CORE_NAMESPACE}-tenant-onboarding-manager}"
TENANT="${TENANT:-onboardtest}"
LDAP_BASE_DN="${LDAP_BASE_DN:-dc=platform,dc=local}"
S3_ENDPOINT="${S3_ENDPOINT:-http://${CORE_NAMESPACE}-seaweedfs-s3.${CORE_NAMESPACE}.svc.cluster.local:8333}"
CLEANUP="${CLEANUP:-no}"

if [[ "$TENANT" != onboardtest* && "$TENANT" != test-* ]]; then
  echo "error: TENANT must start with onboardtest or test- (got '$TENANT')" >&2
  exit 1
fi

for cmd in kubectl jq; do
  command -v "$cmd" >/dev/null 2>&1 || {
    echo "error: $cmd not found" >&2
    exit 1
  }
done

kubectl -n "$CORE_NAMESPACE" get cronjob "$CRONJOB" >/dev/null

echo "== namespace $TENANT =="
if kubectl get namespace "$TENANT" >/dev/null 2>&1; then
  echo "namespace already exists; reusing"
else
  kubectl create namespace "$TENANT"
fi
kubectl label namespace "$TENANT" tenant.platform/tenant=true --overwrite >/dev/null

# Сбросить статус, чтобы менеджер точно прогнал онбординг.
kubectl annotate namespace "$TENANT" \
  tenant.platform/onboarding-status- \
  tenant.platform/onboarding-message- \
  tenant.platform/onboarding-spec-hash- \
  tenant.platform/onboarding-updated-at- \
  tenant.platform/onboarding-validate- \
  tenant.platform/onboarding-ldap- \
  tenant.platform/onboarding-s3- \
  tenant.platform/onboarding-iam- \
  tenant.platform/onboarding-iceberg- \
  tenant.platform/onboarding-oidc- \
  tenant.platform/onboarding-starrocks-ldap- \
  --overwrite >/dev/null 2>&1 || true

JOB_NAME="${CRONJOB}-manual-$(date +%s)"
echo "== job $JOB_NAME =="
kubectl -n "$CORE_NAMESPACE" create job --from=cronjob/"$CRONJOB" "$JOB_NAME"
kubectl -n "$CORE_NAMESPACE" wait --for=condition=complete "job/$JOB_NAME" --timeout=300s || true

echo "== logs =="
kubectl -n "$CORE_NAMESPACE" logs "job/$JOB_NAME" --all-containers=true || true

STATUS="$(kubectl get namespace "$TENANT" -o jsonpath='{.metadata.annotations.tenant\.platform/onboarding-status}' 2>/dev/null || true)"
echo "== annotations =="
kubectl get namespace "$TENANT" -o json | jq -r '
  .metadata.annotations
  | to_entries
  | map(select(.key | startswith("tenant.platform/onboarding")))
  | from_entries
'

if [[ "$STATUS" != "ready" ]]; then
  echo "FAIL: onboarding-status is '${STATUS:-<missing>}', expected 'ready'" >&2
  exit 1
fi
echo "PASS: onboarding-status=ready"

# --- Опциональные проверки через локальные CLI -------------------------------
if command -v aws >/dev/null 2>&1 && [[ -n "${AWS_ACCESS_KEY_ID:-}" && -n "${AWS_SECRET_ACCESS_KEY:-}" ]]; then
  echo "== S3/IAM checks =="
  AWS_DEFAULT_REGION="${AWS_DEFAULT_REGION:-us-east-1}" \
  AWS_EC2_METADATA_DISABLED=true \
    aws --endpoint-url "$S3_ENDPOINT" s3api head-bucket --bucket "${TENANT}-private" >/dev/null
  AWS_DEFAULT_REGION="${AWS_DEFAULT_REGION:-us-east-1}" \
  AWS_EC2_METADATA_DISABLED=true \
    aws --endpoint-url "$S3_ENDPOINT" s3api head-bucket --bucket "${TENANT}-public" >/dev/null
  AWS_DEFAULT_REGION="${AWS_DEFAULT_REGION:-us-east-1}" \
  AWS_EC2_METADATA_DISABLED=true \
    aws --endpoint-url "$S3_ENDPOINT" iam get-group --group-name "${TENANT}-admin" >/dev/null
  AWS_DEFAULT_REGION="${AWS_DEFAULT_REGION:-us-east-1}" \
  AWS_EC2_METADATA_DISABLED=true \
    aws --endpoint-url "$S3_ENDPOINT" iam get-group --group-name "${TENANT}-member" >/dev/null
  AWS_DEFAULT_REGION="${AWS_DEFAULT_REGION:-us-east-1}" \
  AWS_EC2_METADATA_DISABLED=true \
    aws --endpoint-url "$S3_ENDPOINT" iam get-group --group-name "${TENANT}-consumer" >/dev/null
  echo "PASS: S3 buckets and IAM groups exist"
else
  echo "skip: aws CLI or AWS_ACCESS_KEY_ID/AWS_SECRET_ACCESS_KEY not set; S3/IAM checks skipped"
fi

if command -v kubectl >/dev/null 2>&1; then
  echo "== LDAP check =="
  if [[ -n "${LDAP_ADMIN_PASSWORD:-}" ]]; then
    kubectl -n "$CORE_NAMESPACE" exec "${CORE_NAMESPACE}-openldap-0" -- \
      ldapsearch -x -H ldap://localhost:389 \
      -D "cn=admin,${LDAP_BASE_DN}" -w "$LDAP_ADMIN_PASSWORD" \
      -b "ou=groups,${LDAP_BASE_DN}" "(cn=${TENANT}-*)" cn >/dev/null
    echo "PASS: LDAP groups exist"
  else
    echo "skip: LDAP_ADMIN_PASSWORD not set; LDAP check skipped"
  fi
fi

if command -v curl >/dev/null 2>&1; then
  echo "== Iceberg check =="
  kubectl -n "$CORE_NAMESPACE" port-forward "svc/${CORE_NAMESPACE}-iceberg-metastore" 18181:8181 >/tmp/tenant-onboarding-port-forward.log 2>&1 &
  PF_PID=$!
  sleep 2
  curl -fsS "http://127.0.0.1:18181/v1/namespaces/${TENANT}-private" >/dev/null
  curl -fsS "http://127.0.0.1:18181/v1/namespaces/${TENANT}-public" >/dev/null
  kill "$PF_PID" >/dev/null 2>&1 || true
  echo "PASS: Iceberg namespaces exist"
else
  echo "skip: curl not found; Iceberg check skipped"
fi

# --- Опциональная очистка ----------------------------------------------------
if [[ "$CLEANUP" == "yes" ]]; then
  echo "== cleanup =="
  if command -v aws >/dev/null 2>&1 && [[ -n "${AWS_ACCESS_KEY_ID:-}" && -n "${AWS_SECRET_ACCESS_KEY:-}" ]]; then
    export AWS_DEFAULT_REGION="${AWS_DEFAULT_REGION:-us-east-1}"
    export AWS_EC2_METADATA_DISABLED=true
    for group in "${TENANT}-admin" "${TENANT}-member" "${TENANT}-consumer"; do
      POLICY_ARNS=$(aws --endpoint-url "$S3_ENDPOINT" iam list-attached-group-policies \
        --group-name "$group" --query 'AttachedPolicies[].PolicyArn' --output text 2>/dev/null || true)
      for arn in $POLICY_ARNS; do
        aws --endpoint-url "$S3_ENDPOINT" iam detach-group-policy --group-name "$group" --policy-arn "$arn" || true
        aws --endpoint-url "$S3_ENDPOINT" iam delete-policy --policy-arn "$arn" || true
      done
      aws --endpoint-url "$S3_ENDPOINT" iam delete-group --group-name "$group" || true
    done
    for bucket in "${TENANT}-private" "${TENANT}-public"; do
      aws --endpoint-url "$S3_ENDPOINT" s3api delete-bucket --bucket "$bucket" || true
    done
    echo "S3/IAM cleanup attempted"
  else
    echo "skip S3/IAM cleanup: aws CLI/credentials not available"
  fi

  if [[ -n "${LDAP_ADMIN_PASSWORD:-}" ]]; then
    for role in admin member consumer; do
      kubectl -n "$CORE_NAMESPACE" exec "${CORE_NAMESPACE}-openldap-0" -- \
        ldapdelete -x -H ldap://localhost:389 \
        -D "cn=admin,${LDAP_BASE_DN}" -w "$LDAP_ADMIN_PASSWORD" \
        "cn=${TENANT}-${role},ou=groups,${LDAP_BASE_DN}" || true
    done
    echo "LDAP cleanup attempted"
  else
    echo "skip LDAP cleanup: LDAP_ADMIN_PASSWORD not set"
  fi

  if command -v curl >/dev/null 2>&1; then
    kubectl -n "$CORE_NAMESPACE" port-forward "svc/${CORE_NAMESPACE}-iceberg-metastore" 18181:8181 >/tmp/tenant-onboarding-port-forward.log 2>&1 &
    PF_PID=$!
    sleep 2
    for ns in "${TENANT}-private" "${TENANT}-public"; do
      curl -fsS -X DELETE "http://127.0.0.1:18181/v1/namespaces/${ns}" || true
    done
    kill "$PF_PID" >/dev/null 2>&1 || true
    echo "Iceberg cleanup attempted"
  fi

  kubectl delete namespace "$TENANT" --wait=false || true
  echo "namespace deletion requested"
fi
