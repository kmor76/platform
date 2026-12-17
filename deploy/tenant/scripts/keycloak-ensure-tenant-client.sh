#!/usr/bin/env bash
#
# Создание/обновление OIDC-клиента тенанта в существующем realm Keycloak (core).
#
# Один confidential-клиент используется двумя приложениями тенанта:
#   * JupyterHub (generic-oauth): redirect URI <jupyterHost>/hub/oauth_callback;
#   * oauth2-proxy (forward-auth): redirect URI <demoHost>/oauth2/callback.
#
# Realm JSON в core (files/keycloak/platform-realm.json) импортируется только
# при первоначальном создании realm и про тенантов не знает, поэтому клиента
# нужно создать через Admin API — этот скрипт делает это идемпотентно.
#
# Использование:
#   KEYCLOAK_URL='http://core-keycloak.<domain>:30080' \
#   ADMIN_PASSWORD='<common.keycloak.adminPassword>' \
#   CLIENT_ID='<tenant>' \
#   CLIENT_SECRET='<common.oidc.clientSecret>' \
#   REDIRECT_URIS='http://<tenant>-jupyter.<domain>:30080/hub/oauth_callback,http://<tenant>-demo.<domain>:30080/oauth2/callback' \
#     deploy/tenant/scripts/keycloak-ensure-tenant-client.sh
#
# Параметры (env):
#   KEYCLOAK_URL    — публичный URL Keycloak (обязателен), без завершающего /;
#   REALM           — realm (platform);
#   ADMIN_USER      — bootstrap-администратор (admin);
#   ADMIN_PASSWORD  — его пароль (обязателен);
#   CLIENT_ID       — clientId (обязателен; обычно common.name тенанта);
#   CLIENT_SECRET   — client secret (обязателен; common.oidc.clientSecret);
#   REDIRECT_URIS   — redirect URI через запятую или пробел (обязателен);
#   WEB_ORIGINS     — необязательно; по умолчанию origin'ы redirect URI.
#
# Требуется: curl, jq.
set -euo pipefail

KEYCLOAK_URL="${KEYCLOAK_URL:-}"
REALM="${REALM:-platform}"
ADMIN_USER="${ADMIN_USER:-admin}"
ADMIN_PASSWORD="${ADMIN_PASSWORD:-}"
CLIENT_ID="${CLIENT_ID:-}"
CLIENT_SECRET="${CLIENT_SECRET:-}"
REDIRECT_URIS="${REDIRECT_URIS:-}"
WEB_ORIGINS="${WEB_ORIGINS:-}"

for required in KEYCLOAK_URL ADMIN_PASSWORD CLIENT_ID CLIENT_SECRET REDIRECT_URIS; do
  if [[ -z "${!required}" ]]; then
    echo "error: ${required} is required" >&2
    exit 2
  fi
done

for bin in curl jq; do
  command -v "${bin}" >/dev/null 2>&1 || {
    echo "error: ${bin} not found in PATH" >&2
    exit 2
  }
done

KEYCLOAK_URL="${KEYCLOAK_URL%/}"

# Списки redirect URI / web origins. Принимаем запятые и пробелы как
# разделители, чтобы значение было удобно задавать одной строкой.
IFS=', ' read -r -a REDIRECTS <<< "${REDIRECT_URIS//,/ }"
if [[ ${#REDIRECTS[@]} -eq 0 ]]; then
  echo "error: REDIRECT_URIS contains no entries" >&2
  exit 2
fi

if [[ -z "${WEB_ORIGINS}" ]]; then
  origins=()
  for uri in "${REDIRECTS[@]}"; do
    origins+=("$(sed -E 's#^(https?://[^/]+).*#\1#' <<< "${uri}")")
  done
  WEB_ORIGINS="$(printf '%s\n' "${origins[@]}" | sort -u | paste -sd ' ' -)"
fi
IFS=', ' read -r -a ORIGINS <<< "${WEB_ORIGINS//,/ }"

REDIRECTS_JSON="$(printf '%s\n' "${REDIRECTS[@]}" | jq -R . | jq -s -c .)"
ORIGINS_JSON="$(printf '%s\n' "${ORIGINS[@]}" | jq -R . | jq -s -c .)"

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
  --arg secret "${CLIENT_SECRET}" \
  --argjson redirectUris "${REDIRECTS_JSON}" \
  --argjson webOrigins "${ORIGINS_JSON}" \
  '{
    clientId: $clientId,
    name: ("Tenant " + $clientId),
    description: "Tenant OIDC client: JupyterHub + oauth2-proxy",
    enabled: true,
    protocol: "openid-connect",
    publicClient: false,
    clientAuthenticatorType: "client-secret",
    secret: $secret,
    standardFlowEnabled: true,
    implicitFlowEnabled: false,
    directAccessGrantsEnabled: false,
    serviceAccountsEnabled: false,
    frontchannelLogout: true,
    redirectUris: $redirectUris,
    webOrigins: $webOrigins,
    defaultClientScopes: [
      "basic",
      "profile",
      "email",
      "roles",
      "web-origins",
      "acr",
      "groups"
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

echo "OK: client ${CLIENT_ID} is configured in realm ${REALM}"
printf '  redirectUris: %s\n' "${REDIRECTS_JSON}"
printf '  webOrigins:   %s\n' "${ORIGINS_JSON}"
