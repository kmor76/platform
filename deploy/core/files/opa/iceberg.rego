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
#   * проверяются issuer, audience и azp: clientId, additionalClientIds
#     или один из clientIdPatterns (per-tenant сервисные клиенты StarRocks);
#   * JWKS кэшируется в OPA на common.apisix.opa.auth.jwksCacheSeconds.
#
# Авторизация:
#   * группы тенанта: <tenant>-admin, <tenant>-member, <tenant>-consumer;
#   * namespace тенанта: <tenant>-private, <tenant>-public;
#   * <tenant>-admin и <tenant>-member — read/write в оба namespace тенанта;
#   * <tenant>-consumer — read-only в <tenant>-public;
#   * <tenant>-admin не управляет жизненным циклом namespace;
#   * platform-admin (глобальная группа) — единственная, кому разрешены
#     POST /v1/namespaces, DELETE /v1/namespaces/{ns} и
#     POST /v1/namespaces/{ns}/properties;
#   * platform-admin не получает доступ к данным тенантов;
#   * OPTIONS (CORS preflight) разрешён без токена.
#
# Важно: APISIX OPA-плагин не передаёт тело запроса в OPA. Поэтому при
# создании namespace (POST /v1/namespaces) проверить имя из body невозможно:
# platform-admin считается доверенной группой, которая создаёт только
# <tenant>-private и <tenant>-public. Любой другой namespace будет недоступен
# тенантам, потому что доступ проверяется по точному имени.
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
{{- $issuer = printf "http://%s:%v/realms/%s" (include "core.keycloakHost" .) .Values.common.ingress.httpPort .Values.common.keycloak.realm -}}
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
additional_client_ids := {{ $auth.additionalClientIds | default list | toJson }}
client_id_patterns := {{ $auth.clientIdPatterns | default list | toJson }}
jwks_cache_seconds := {{ $auth.jwksCacheSeconds | int }}

# --- Методы и пути ----------------------------------------------------------
read_methods := {"GET", "HEAD"}
write_methods := {"POST", "PUT", "PATCH", "DELETE"}
allowed_methods := read_methods | write_methods | {"OPTIONS"}

iceberg_path if {
    input.request.path == "/v1"
}

iceberg_path if {
    startswith(input.request.path, "/v1/")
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

client_azp_allowed(azp) if {
    is_string(azp)
    azp == client_id
}

client_azp_allowed(azp) if {
    is_string(azp)
    azp in additional_client_ids
}

client_azp_allowed(azp) if {
    is_string(azp)
    some pattern in client_id_patterns
    is_string(pattern)
    regex.match(pattern, azp)
}

token_valid if {
    verified_claims.iss == issuer
    client_azp_allowed(verified_claims.azp)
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

# --- Группы: <tenant>-admin / <tenant>-member / <tenant>-consumer ------------
# Keycloak может отдавать полный путь группы ("/tenant-member"), поэтому
# ведущий слэш убираем.
norm_groups := {group |
    some raw_group in token_groups
    is_string(raw_group)
    group := trim_prefix(raw_group, "/")
    group != ""
}

# platform-admin — глобальная группа управления namespace, а не тенант
# "platform". Она не участвует в tenant-правах на данные.
tenant_groups := norm_groups - {"platform-admin"}

role_of_group(group) := "admin" if endswith(group, "-admin")
role_of_group(group) := "member" if endswith(group, "-member")
role_of_group(group) := "consumer" if endswith(group, "-consumer")

tenant_of_group(group) := tenant if {
    role := role_of_group(group)
    tenant := trim_suffix(group, sprintf("-%s", [role]))
    tenant != ""
}

is_platform_admin if {
    "platform-admin" in norm_groups
}

has_known_role if {
    some group in tenant_groups
    role_of_group(group) != ""
}

has_known_role if {
    is_platform_admin
}

# --- Разбор пути ------------------------------------------------------------
path_segments := split(trim(input.request.path, "/"), "/") if {
    is_string(input.request.path)
    iceberg_path
}

namespace_path if {
    count(path_segments) >= 3
    path_segments[0] == "v1"
    path_segments[1] == "namespaces"
}

# Iceberg кодирует namespace в пути; вложенные namespace разделяются %1F.
# После decode имя с %1F не совпадёт с <tenant>-private/<tenant>-public и
# будет запрещено.
request_namespace := namespace if {
    namespace_path
    namespace := urlquery.decode(path_segments[2])
}

is_namespaces_collection if {
    count(path_segments) == 2
    path_segments[0] == "v1"
    path_segments[1] == "namespaces"
}

is_global_read_path if {
    count(path_segments) == 2
    path_segments[0] == "v1"
    path_segments[1] in {"config", "namespaces"}
}

is_create_namespace_request if {
    input.request.method == "POST"
    is_namespaces_collection
}

is_drop_namespace_request if {
    input.request.method == "DELETE"
    count(path_segments) == 3
    path_segments[0] == "v1"
    path_segments[1] == "namespaces"
}

is_update_namespace_properties_request if {
    input.request.method == "POST"
    count(path_segments) == 4
    path_segments[0] == "v1"
    path_segments[1] == "namespaces"
    path_segments[3] == "properties"
}

is_namespace_read_request if {
    input.request.method in read_methods
    count(path_segments) == 3
    path_segments[0] == "v1"
    path_segments[1] == "namespaces"
}

# rename/transactions не проверяются по body: цель может быть в другом
# namespace, поэтому запрещаем их целиком.
is_rename_request if {
    input.request.method == "POST"
    endswith(input.request.path, "/tables/rename")
}

is_rename_request if {
    input.request.method == "POST"
    endswith(input.request.path, "/views/rename")
}

is_namespace_data_request if {
    count(path_segments) >= 4
    path_segments[0] == "v1"
    path_segments[1] == "namespaces"
    not is_rename_request
    not is_update_namespace_properties_request
}

# POST .../tables/{table}/plan — read-only операция (server-side planning).
is_read_only_post if {
    input.request.method == "POST"
    endswith(input.request.path, "/plan")
}

request_action := "read" if {
    input.request.method in read_methods
}

request_action := "read" if {
    is_read_only_post
}

request_action := "write" if {
    input.request.method in write_methods
    not is_read_only_post
}

# --- Права на namespace -----------------------------------------------------
tenant_private(tenant) := sprintf("%s-private", [tenant])
tenant_public(tenant) := sprintf("%s-public", [tenant])

can_read_namespace(namespace) if {
    some group in tenant_groups
    role_of_group(group) in {"admin", "member"}
    tenant := tenant_of_group(group)
    namespace in {tenant_private(tenant), tenant_public(tenant)}
}

can_read_namespace(namespace) if {
    some group in tenant_groups
    role_of_group(group) == "consumer"
    tenant := tenant_of_group(group)
    namespace == tenant_public(tenant)
}

can_write_namespace(namespace) if {
    some group in tenant_groups
    role_of_group(group) in {"admin", "member"}
    tenant := tenant_of_group(group)
    namespace in {tenant_private(tenant), tenant_public(tenant)}
}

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

# config и список namespace — любому пользователю с известной группой.
# Список раскрывает имена всех namespace; это осознанно принятая утечка.
allow if {
    auth_enabled
    not is_preflight
    token_valid
    has_known_role
    input.request.method in read_methods
    is_global_read_path
}

# Создание namespace — только platform-admin.
# Имя из body не проверяется: APISIX не передаёт body в OPA.
allow if {
    auth_enabled
    not is_preflight
    token_valid
    is_platform_admin
    is_create_namespace_request
}

# Drop namespace — только platform-admin.
allow if {
    auth_enabled
    not is_preflight
    token_valid
    is_platform_admin
    is_drop_namespace_request
}

# Изменение properties namespace — только platform-admin.
allow if {
    auth_enabled
    not is_preflight
    token_valid
    is_platform_admin
    is_update_namespace_properties_request
}

# Загрузка/HEAD namespace.
allow if {
    auth_enabled
    not is_preflight
    token_valid
    is_namespace_read_request
    can_read_namespace(request_namespace)
}

# Чтение данных (таблицы, views, plan).
allow if {
    auth_enabled
    not is_preflight
    token_valid
    is_namespace_data_request
    request_action == "read"
    can_read_namespace(request_namespace)
}

# Запись данных (создание/commit/drop таблиц и views).
allow if {
    auth_enabled
    not is_preflight
    token_valid
    is_namespace_data_request
    request_action == "write"
    can_write_namespace(request_namespace)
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

reason := "namespace or token group is not allowed by the iceberg OPA policy" if {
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
