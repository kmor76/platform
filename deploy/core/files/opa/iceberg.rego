# =============================================================================
# Политика OPA для Iceberg REST API за APISIX.
#
# APISIX-плагин `opa` (см. values/apisix.yaml) на каждый запрос вызывает:
#
#   POST http://<name>-opa.<name>.svc.cluster.local:8181/v1/data/iceberg
#
# с документом input, содержащим request.method, request.path, headers и т.д.
# Ответ OPA должен быть объектом с полем `allow`. Дополнительно можно вернуть
# `reason`, `headers` и `status_code` — APISIX отдаст их клиенту при отказе.
#
# Аутентификация:
#   * bearer-токен берётся из Authorization: Bearer <jwt>;
#   * подпись проверяется через io.jwt.decode_verify по JWKS Keycloak;
#   * проверяются issuer, audience и clientId (azp);
#   * JWKS кэшируется в OPA на common.apisix.opa.auth.jwksCacheSeconds.
#
# Авторизация по группам Keycloak:
#   * группы с суффиксом -member   — чтение и запись;
#   * группы с суффиксом -consumer — только чтение;
#   * OPTIONS (CORS preflight) разрешён без токена.
#
# Файл рендерится через Helm `tpl` (см. templates/opa/opa.yaml), поэтому
# значения ниже подставляются из common.apisix.opa.auth.*.
# =============================================================================

{{- $auth := .Values.common.apisix.opa.auth -}}
{{- $issuer := $auth.issuer -}}
{{- $jwksUrl := $auth.jwksUrl -}}
{{- if $auth.enabled -}}
{{- if not $issuer -}}
{{- if not (include "core.keycloakHost" .) -}}
{{- fail "common.domain (or common.hosts.keycloakHost) or common.apisix.opa.auth.issuer is required when common.apisix.opa.auth.enabled=true" -}}
{{- end -}}
{{- $issuer = printf "http://%s:%v/realms/%s" (include "core.keycloakHost" .) .Values.common.gateway.httpPort .Values.common.keycloak.realm -}}
{{- end -}}
{{- if not $jwksUrl -}}
{{- $jwksUrl = printf "http://%s/realms/%s/protocol/openid-connect/certs" (include "core.svc" (list . "keycloak-http")) .Values.common.keycloak.realm -}}
{{- end -}}
{{- end }}

package iceberg

import future.keywords.if
import future.keywords.in

# --- Конфигурация (рендерится Helm) -----------------------------------------
auth_enabled := {{ $auth.enabled | toJson }}
issuer := {{ $issuer | toJson }}
jwks_url := {{ $jwksUrl | toJson }}
audience := {{ $auth.audience | toJson }}
client_id := {{ $auth.clientId | toJson }}
jwks_cache_seconds := {{ $auth.jwksCacheSeconds | int }}

# --- Методы и пути ----------------------------------------------------------
read_methods := {"GET", "HEAD", "OPTIONS"}
write_methods := {"POST", "PUT", "PATCH", "DELETE"}
allowed_methods := read_methods | write_methods

iceberg_path if {
    startswith(input.request.path, "/v1")
}

is_preflight if {
    input.request.method == "OPTIONS"
    iceberg_path
}

# --- Извлечение bearer-токена ----------------------------------------------
bearer_token := token if {
    header := input.request.headers.authorization
    is_string(header)
    parts := split(header, " ")
    count(parts) == 2
    lower(parts[0]) == "bearer"
    token := parts[1]
    token != ""
}

# --- JWKS Keycloak ----------------------------------------------------------
# http.send кэширует ответ; при недоступном Keycloak и пустом кэше правила
# ниже становятся undefined, и запрос закрывается (fail closed).
jwks_response := http.send({
    "method": "get",
    "url": jwks_url,
    "timeout": "2s",
    "cache": true,
    "force_cache": true,
    "force_cache_duration_seconds": jwks_cache_seconds,
}) if {
    auth_enabled
}

# Keycloak отдаёт в JWKS и signing-ключи (use=sig), и encryption-ключи
# (use=enc, RSA-OAEP). io.jwt.decode_verify не должен получать последние.
signing_keys := [key |
    some key in jwks_response.body.keys
    key.use == "sig"
]

jwks := json.marshal({"keys": signing_keys}) if {
    auth_enabled
    count(signing_keys) > 0
}

verified_claims := claims if {
    auth_enabled
    [valid, _, claims] := io.jwt.decode_verify(bearer_token, {
        "cert": jwks,
        "iss": issuer,
        "aud": audience,
    })
    valid == true
}

default token_valid := false

token_valid if {
    verified_claims.iss == issuer
    verified_claims.azp == client_id
}

# Keycloak обычно отдаёт groups массивом, но допускаем и строку.
token_groups := groups if {
    groups := verified_claims.groups
    is_array(groups)
}

token_groups := [group] if {
    group := verified_claims.groups
    is_string(group)
    group != ""
}

group_can_read(group) if endswith(group, "-member")
group_can_read(group) if endswith(group, "-consumer")
group_can_write(group) if endswith(group, "-member")

# --- Разрешение запроса -----------------------------------------------------
default allow := false

# Аварийный режим: auth выключен, действует прежняя permissive-политика.
allow if {
    not auth_enabled
    input.request.method in allowed_methods
    iceberg_path
}

# CORS preflight не несёт Authorization — пропускаем без токена.
allow if {
    auth_enabled
    is_preflight
}

# Чтение: *-member или *-consumer.
allow if {
    auth_enabled
    not is_preflight
    token_valid
    iceberg_path
    input.request.method in read_methods
    some group in token_groups
    group_can_read(group)
}

# Запись: только *-member.
allow if {
    auth_enabled
    not is_preflight
    token_valid
    iceberg_path
    input.request.method in write_methods
    some group in token_groups
    group_can_write(group)
}

# --- Причина и HTTP-статус отказа -------------------------------------------
reason := "request method or path is not allowed by the iceberg OPA policy" if {
    not auth_enabled
    not allow
}

reason := "missing or invalid bearer token" if {
    auth_enabled
    not is_preflight
    not token_valid
}

reason := "request method, path, or token group is not allowed by the iceberg OPA policy" if {
    auth_enabled
    not is_preflight
    token_valid
    not allow
}

status_code := 403 if {
    not auth_enabled
    not allow
}

status_code := 401 if {
    auth_enabled
    not is_preflight
    not token_valid
}

status_code := 403 if {
    auth_enabled
    not is_preflight
    token_valid
    not allow
}

headers := {"WWW-Authenticate": "Bearer"} if {
    auth_enabled
    not is_preflight
    not token_valid
}
