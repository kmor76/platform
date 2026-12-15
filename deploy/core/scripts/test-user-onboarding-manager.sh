#!/usr/bin/env bash
# =============================================================================
# Smoke-тест user-onboarding-manager.
#
# Создаёт тестовый PlatformUser (uid обязан начинаться с onboardtest или
# test-), ждёт Ready=True и проверяет, что Secret с LDAP- и S3-кредами создан.
#
# Использование:
#   CORE_NAMESPACE=core TENANT=tenant1 UID=onboardtest-user \
#     ./deploy/core/scripts/test-user-onboarding-manager.sh
#
# Учётка создаётся в тенанте TENANT с ролью ROLE (по умолчанию member).
# После проверки PlatformUser удаляется (finalizer выполнит offboarding).
# =============================================================================
set -euo pipefail

CORE_NAMESPACE="${CORE_NAMESPACE:-core}"
USERS_NAMESPACE="${USERS_NAMESPACE:-${CORE_NAMESPACE}-users}"
TENANT="${TENANT:?set TENANT to an onboarded tenant}"
UID="${UID:-onboardtest-user}"
ROLE="${ROLE:-member}"
KEEP="${KEEP:-no}"
TIMEOUT="${TIMEOUT:-180}"

if [[ "$UID" != onboardtest* && "$UID" != test-* ]]; then
  echo "error: UID must start with onboardtest or test- (got '$UID')" >&2
  exit 1
fi
if [[ "$ROLE" != admin && "$ROLE" != member && "$ROLE" != consumer ]]; then
  echo "error: ROLE must be admin, member or consumer" >&2
  exit 1
fi

for cmd in kubectl jq; do
  command -v "$cmd" >/dev/null 2>&1 || {
    echo "error: $cmd not found" >&2
    exit 1
  }
done

kubectl get namespace "$TENANT" >/dev/null
STATUS="$(kubectl get namespace "$TENANT" \
  -o jsonpath='{.metadata.annotations.tenant\.platform/onboarding-status}' 2>/dev/null || true)"
if [[ "$STATUS" != "ready" ]]; then
  echo "error: tenant $TENANT onboarding-status is '${STATUS:-<missing>}', expected ready" >&2
  exit 1
fi

kubectl -n "$CORE_NAMESPACE" get deployment "${CORE_NAMESPACE}-user-onboarding-manager" >/dev/null

echo "== PlatformUser $UID -> $TENANT/$ROLE =="
kubectl apply -f - <<EOF
apiVersion: platform.openlh.dev/v1alpha1
kind: PlatformUser
metadata:
  name: $UID
  namespace: $USERS_NAMESPACE
spec:
  uid: $UID
  displayName: Onboarding Test User
  email: $UID@example.invalid
  memberships:
    - tenant: $TENANT
      role: $ROLE
  credentials:
    mode: generated
  deletionPolicy: Disable
EOF

echo "== wait for Ready=True (up to ${TIMEOUT}s) =="
for ((i = 0; i < TIMEOUT; i += 5)); do
  READY="$(kubectl -n "$USERS_NAMESPACE" get platformuser "$UID" \
    -o jsonpath='{.status.conditions[?(@.type=="Ready")].status}' 2>/dev/null || true)"
  if [[ "$READY" == "True" ]]; then
    break
  fi
  sleep 5
done
if [[ "${READY:-}" != "True" ]]; then
  echo "FAIL: PlatformUser is not Ready" >&2
  kubectl -n "$USERS_NAMESPACE" get platformuser "$UID" -o yaml || true
  kubectl -n "$CORE_NAMESPACE" logs deploy/"${CORE_NAMESPACE}-user-onboarding-manager" --tail=100 || true
  exit 1
fi

echo "== status =="
kubectl -n "$USERS_NAMESPACE" get platformuser "$UID" -o yaml | \
  jq -r '.status | {ldapDN, secretName, conditions}'

echo "== Secret keys =="
SECRET="platform-user-${UID}"
for key in LDAP_BIND_DN LDAP_PASSWORD S3_ACCESS_KEY_ID S3_SECRET_ACCESS_KEY; do
  VALUE="$(kubectl -n "$USERS_NAMESPACE" get secret "$SECRET" \
    -o jsonpath="{.data.${key}}" 2>/dev/null || true)"
  if [[ -z "$VALUE" ]]; then
    echo "FAIL: $SECRET has no $key" >&2
    exit 1
  fi
done
echo "PASS: $SECRET contains LDAP and S3 credentials"

if [[ "$KEEP" == "yes" ]]; then
  echo "KEEP=yes: PlatformUser $UID left in place"
else
  echo "== cleanup =="
  kubectl -n "$USERS_NAMESPACE" delete platformuser "$UID" --wait=false || true
fi
