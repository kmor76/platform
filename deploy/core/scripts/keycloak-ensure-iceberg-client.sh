#!/usr/bin/env bash
#
# Создание/обновление Keycloak-клиента iceberg в существующем realm.
#
# Realm JSON (files/keycloak/platform-realm.json) импортируется Keycloak только
# при первоначальном создании realm. На уже работающем стенде клиента нужно
# создать через Admin API — этот скрипт делает это идемпотентно.
#
# Использование:
#   ADMIN_PASSWORD='<common.keycloak.adminPassword>' \
#     deploy/core/scripts/keycloak-ensure-iceberg-client.sh
#
# Параметры (env):
#   KEYCLOAK_URL    — публичный URL Keycloak (по умолчанию dev-стенд ниже)
#   REALM           — realm (platform)
#   ADMIN_USER      — bootstrap-администратор (admin)
#   ADMIN_PASSWORD  — его пароль (обязателен)
#   CLIENT_ID       — clientId (iceberg)
#   AUDIENCE        — audience, добавляемый в токен (iceberg)
#
# Требуется: curl, jq.
set -euo pipefail

KEYCLOAK_URL="${KEYCLOAK_URL:-http://core-keycloak.89.169.130.142.nip.io:30080}"
REALM="${REALM:-platform}"
ADMIN_USER="${ADMIN_USER:-admin}"
CLIENT_ID="${CLIENT_ID:-iceberg}"
AUDIENCE="${AUDIENCE:-iceberg}"

if [[ -z "${ADMIN_PASSWORD:-}" ]]; then
  echo "error: ADMIN_PASSWORD is required" >&2
  exit 2
fi

for bin in curl jq; do
  command -v "${bin}" >/dev/null 2>&1 || {
    echo "error: ${bin} not found in PATH" >&2
    exit 2
  }
done

KEYCLOAK_URL="${KEYCLOAK_URL%/}"

echo "Getting admin token from ${KEYCLOAK_URL}/realms/master ..."
ADMIN_TOKEN="$(curl -fsS -X POST \
  "${KEYCLOAK_URL}/realms/master/protocol/openid-connect/token" \
  -H 'Content-Type: application/x-www-form-urlencoded' \
  --data-urlencode 'client_id=admin-cli' \
  --data-urlencode 'grant_type=password' \
  --data-urlencode "username=${ADMIN_USER}" \
  --data-urlencode "password=${ADMIN_PASSWORD}" \
  | jq -er '.access_token')"

echo "Looking up client ${CLIENT_ID} in realm ${REALM} ..."
CLIENTS_JSON="$(curl -fsS \
  -H "Authorization: Bearer ${ADMIN_TOKEN}" \
  "${KEYCLOAK_URL}/admin/realms/${REALM}/clients?clientId=${CLIENT_ID}")"
INTERNAL_ID="$(jq -r '.[0].id // empty' <<<"${CLIENTS_JSON}")"

CLIENT_JSON="$(jq -n \
  --arg clientId "${CLIENT_ID}" \
  --arg audience "${AUDIENCE}" \
  '{
    clientId: $clientId,
    name: "Iceberg REST",
    description: "Iceberg REST catalog behind APISIX + OPA",
    enabled: true,
    protocol: "openid-connect",
    publicClient: true,
    standardFlowEnabled: false,
    implicitFlowEnabled: false,
    directAccessGrantsEnabled: true,
    serviceAccountsEnabled: false,
    frontchannelLogout: false,
    defaultClientScopes: [
      "basic",
      "profile",
      "email",
      "roles",
      "web-origins",
      "acr",
      "groups"
    ],
    protocolMappers: [
      {
        name: "iceberg-audience",
        protocol: "openid-connect",
        protocolMapper: "oidc-audience-mapper",
        consentRequired: false,
        config: {
          "included.custom.audience": $audience,
          "access.token.claim": "true",
          "id.token.claim": "false"
        }
      }
    ]
  }')"

if [[ -n "${INTERNAL_ID}" ]]; then
  echo "Client exists (id=${INTERNAL_ID}), updating ..."
  CLIENT_JSON="$(jq --arg id "${INTERNAL_ID}" '. + {id: $id}' <<<"${CLIENT_JSON}")"
  curl -fsS -X PUT \
    -H "Authorization: Bearer ${ADMIN_TOKEN}" \
    -H 'Content-Type: application/json' \
    --data-binary "${CLIENT_JSON}" \
    "${KEYCLOAK_URL}/admin/realms/${REALM}/clients/${INTERNAL_ID}" >/dev/null
else
  echo "Client not found, creating ..."
  curl -fsS -X POST \
    -H "Authorization: Bearer ${ADMIN_TOKEN}" \
    -H 'Content-Type: application/json' \
    --data-binary "${CLIENT_JSON}" \
    "${KEYCLOAK_URL}/admin/realms/${REALM}/clients" >/dev/null
fi

echo "OK: client ${CLIENT_ID} is configured in realm ${REALM} (audience=${AUDIENCE})"
echo
echo "Check a token:"
echo "  curl -s -X POST '${KEYCLOAK_URL}/realms/${REALM}/protocol/openid-connect/token' \\"
echo "    -d client_id=${CLIENT_ID} -d grant_type=password \\"
echo "    -d username=platform-admin -d password=platform-admin"
