# =============================================================================
# Unit-тесты политики iceberg: tenant/namespace RBAC.
#
# Запуск (после рендера Helm, потому что iceberg.rego содержит tpl-выражения):
#
#   helm template core-umbrella deploy/core \
#     -f live/cluster1/core/values.local.yaml --show-only templates/opa/opa.yaml \
#     | python3 -c 'import sys,yaml; print(yaml.safe_load(sys.stdin)["data"]["iceberg.rego"])' \
#     > /tmp/iceberg.rego
#   opa test /tmp/iceberg.rego deploy/core/files/opa/iceberg_test.rego -v
#
# Проверяется авторизация по группам/методам/namespace. Реальную проверку
# подписи JWT и загрузку JWKS тестируйте в кластере: http.send и JWKS
# Keycloak здесь не мокаются.
# =============================================================================

package iceberg

import future.keywords.if

# Группы тенанта `tenant` и чужого тенанта `tenant2`.
member := {"iss": issuer, "azp": client_id, "groups": ["tenant-member"]}
consumer := {"iss": issuer, "azp": client_id, "groups": ["tenant-consumer"]}
admin := {"iss": issuer, "azp": client_id, "groups": ["tenant-admin"]}
platform_admin := {"iss": issuer, "azp": client_id, "groups": ["platform-admin"]}
starrocks_member := {"iss": issuer, "azp": "tenant-starrocks", "groups": ["tenant-member"]}
starrocks_consumer := {"iss": issuer, "azp": "tenant-starrocks-consumer", "groups": ["tenant-consumer"]}
unknown_client := {"iss": issuer, "azp": "evil-client", "groups": ["tenant-member"]}

# --- member: read/write в оба namespace своего тенанта ----------------------
test_member_can_read_own_public if {
	allow with input.request.method as "GET"
		with input.request.path as "/v1/namespaces/tenant-public/tables"
		with verified_claims as member
}

test_member_can_read_own_private if {
	allow with input.request.method as "GET"
		with input.request.path as "/v1/namespaces/tenant-private/tables"
		with verified_claims as member
}

test_member_can_write_own_public if {
	allow with input.request.method as "POST"
		with input.request.path as "/v1/namespaces/tenant-public/tables"
		with verified_claims as member
}

test_member_can_write_own_private if {
	allow with input.request.method as "POST"
		with input.request.path as "/v1/namespaces/tenant-private/tables"
		with verified_claims as member
}

test_member_cannot_read_other_tenant if {
	not allow with input.request.method as "GET"
		with input.request.path as "/v1/namespaces/tenant2-public/tables"
		with verified_claims as member
}

test_member_cannot_write_other_tenant if {
	not allow with input.request.method as "POST"
		with input.request.path as "/v1/namespaces/tenant2-private/tables"
		with verified_claims as member
}

# --- admin: read/write данные, но не lifecycle namespace --------------------
test_admin_can_read_own_private if {
	allow with input.request.method as "GET"
		with input.request.path as "/v1/namespaces/tenant-private/tables"
		with verified_claims as admin
}

test_admin_can_write_own_public if {
	allow with input.request.method as "POST"
		with input.request.path as "/v1/namespaces/tenant-public/tables"
		with verified_claims as admin
}

test_admin_cannot_create_namespace if {
	not allow with input.request.method as "POST"
		with input.request.path as "/v1/namespaces"
		with verified_claims as admin
}

test_admin_cannot_drop_namespace if {
	not allow with input.request.method as "DELETE"
		with input.request.path as "/v1/namespaces/tenant-public"
		with verified_claims as admin
}

test_admin_cannot_update_namespace_properties if {
	not allow with input.request.method as "POST"
		with input.request.path as "/v1/namespaces/tenant-public/properties"
		with verified_claims as admin
}

# --- platform-admin: только lifecycle namespace -----------------------------
test_platform_admin_can_create_namespace if {
	allow with input.request.method as "POST"
		with input.request.path as "/v1/namespaces"
		with verified_claims as platform_admin
}

test_platform_admin_can_create_namespace_trailing_slash if {
	allow with input.request.method as "POST"
		with input.request.path as "/v1/namespaces/"
		with verified_claims as platform_admin
}

test_platform_admin_can_drop_namespace if {
	allow with input.request.method as "DELETE"
		with input.request.path as "/v1/namespaces/tenant2-public"
		with verified_claims as platform_admin
}

test_platform_admin_can_update_namespace_properties if {
	allow with input.request.method as "POST"
		with input.request.path as "/v1/namespaces/tenant2-public/properties"
		with verified_claims as platform_admin
}

test_platform_admin_cannot_read_tenant_data if {
	not allow with input.request.method as "GET"
		with input.request.path as "/v1/namespaces/tenant-public/tables"
		with verified_claims as platform_admin
}

test_platform_admin_can_list_namespaces if {
	allow with input.request.method as "GET"
		with input.request.path as "/v1/namespaces"
		with verified_claims as platform_admin
}

test_platform_admin_can_read_config if {
	allow with input.request.method as "GET"
		with input.request.path as "/v1/config"
		with verified_claims as platform_admin
}

# --- consumer: read-only в <tenant>-public ---------------------------------
test_consumer_can_read_public if {
	allow with input.request.method as "GET"
		with input.request.path as "/v1/namespaces/tenant-public/tables"
		with verified_claims as consumer
}

test_consumer_cannot_read_private if {
	not allow with input.request.method as "GET"
		with input.request.path as "/v1/namespaces/tenant-private/tables"
		with verified_claims as consumer
}

test_consumer_cannot_write_public if {
	not allow with input.request.method as "POST"
		with input.request.path as "/v1/namespaces/tenant-public/tables"
		with verified_claims as consumer
}

test_consumer_cannot_read_other_tenant if {
	not allow with input.request.method as "GET"
		with input.request.path as "/v1/namespaces/tenant2-public/tables"
		with verified_claims as consumer
}

test_consumer_can_plan_public if {
	allow with input.request.method as "POST"
		with input.request.path as "/v1/namespaces/tenant-public/tables/t/plan"
		with verified_claims as consumer
}

test_consumer_cannot_plan_private if {
	not allow with input.request.method as "POST"
		with input.request.path as "/v1/namespaces/tenant-private/tables/t/plan"
		with verified_claims as consumer
}

# --- Объединение групп и разбор JWT ----------------------------------------
test_multi_group_union if {
	allow with input.request.method as "GET"
		with input.request.path as "/v1/namespaces/tenant2-public/tables"
		with verified_claims as {"iss": issuer, "azp": client_id, "groups": ["tenant-member", "tenant2-consumer"]}
}

test_multi_group_union_denies_private if {
	not allow with input.request.method as "GET"
		with input.request.path as "/v1/namespaces/tenant2-private/tables"
		with verified_claims as {"iss": issuer, "azp": client_id, "groups": ["tenant-member", "tenant2-consumer"]}
}

test_leading_slash_in_group if {
	allow with input.request.method as "GET"
		with input.request.path as "/v1/namespaces/tenant-public/tables"
		with verified_claims as {"iss": issuer, "azp": client_id, "groups": ["/tenant-member"]}
}

test_group_as_string if {
	allow with input.request.method as "GET"
		with input.request.path as "/v1/namespaces/tenant-public/tables"
		with verified_claims as {"iss": issuer, "azp": client_id, "groups": "tenant-member"}
}

# --- Защита от обхода через путь -------------------------------------------
test_nested_namespace_denied if {
	not allow with input.request.method as "GET"
		with input.request.path as "/v1/namespaces/tenant-public%1Fevil/tables"
		with verified_claims as member
}

test_unknown_path_denied if {
	not allow with input.request.method as "GET"
		with input.request.path as "/v1/namespaces/tenant-public/tables/t"
		with verified_claims as {"iss": issuer, "azp": client_id, "groups": ["platform-user"]}
}

# --- Операции с телом, цель которых не проверяется --------------------------
test_table_rename_denied if {
	not allow with input.request.method as "POST"
		with input.request.path as "/v1/namespaces/tenant-public/tables/rename"
		with verified_claims as member
}

test_global_table_rename_denied if {
	not allow with input.request.method as "POST"
		with input.request.path as "/v1/tables/rename"
		with verified_claims as admin
}

test_view_rename_denied if {
	not allow with input.request.method as "POST"
		with input.request.path as "/v1/namespaces/tenant-public/views/rename"
		with verified_claims as member
}

test_transactions_commit_denied if {
	not allow with input.request.method as "POST"
		with input.request.path as "/v1/transactions/commit"
		with verified_claims as admin
}

# --- Общие endpoint'ы -------------------------------------------------------
test_config_allowed_for_consumer if {
	allow with input.request.method as "GET"
		with input.request.path as "/v1/config"
		with verified_claims as consumer
}

test_list_namespaces_allowed_for_consumer if {
	allow with input.request.method as "GET"
		with input.request.path as "/v1/namespaces"
		with verified_claims as consumer
}

test_load_namespace_allowed_for_member if {
	allow with input.request.method as "GET"
		with input.request.path as "/v1/namespaces/tenant-public"
		with verified_claims as member
}

# --- Отказы ----------------------------------------------------------------
test_unknown_group_cannot_read if {
	not allow with input.request.method as "GET"
		with input.request.path as "/v1/config"
		with verified_claims as {"iss": issuer, "azp": client_id, "groups": ["platform-user"]}
}

test_no_groups_cannot_read if {
	not allow with input.request.method as "GET"
		with input.request.path as "/v1/config"
		with verified_claims as {"iss": issuer, "azp": client_id}
}

test_options_without_token if {
	allow with input.request.method as "OPTIONS"
		with input.request.path as "/v1/config"
}

test_propfind_denied if {
	not allow with input.request.method as "PROPFIND"
		with input.request.path as "/v1/config"
		with verified_claims as member
}

test_status_401_without_token if {
	status_code == 401 with input.request.method as "GET"
		with input.request.path as "/v1/config"
		with verified_claims as {}
}

test_status_403_for_consumer_write if {
	status_code == 403 with input.request.method as "POST"
		with input.request.path as "/v1/namespaces/tenant-public/tables"
		with verified_claims as consumer
}

# --- Сервисный клиент StarRocks: per-tenant confidential-клиент -------------
test_starrocks_service_client_can_read_own_public if {
	allow with input.request.method as "GET"
		with input.request.path as "/v1/namespaces/tenant-public/tables"
		with verified_claims as starrocks_member
}

test_starrocks_service_client_can_write_own_private if {
	allow with input.request.method as "POST"
		with input.request.path as "/v1/namespaces/tenant-private/tables"
		with verified_claims as starrocks_member
}

test_starrocks_consumer_service_client_can_read_public if {
	allow with input.request.method as "GET"
		with input.request.path as "/v1/namespaces/tenant-public/tables"
		with verified_claims as starrocks_consumer
}

test_starrocks_consumer_service_client_cannot_write if {
	not allow with input.request.method as "POST"
		with input.request.path as "/v1/namespaces/tenant-public/tables"
		with verified_claims as starrocks_consumer
}

test_starrocks_consumer_service_client_cannot_read_private if {
	not allow with input.request.method as "GET"
		with input.request.path as "/v1/namespaces/tenant-private/tables"
		with verified_claims as starrocks_consumer
}

test_unknown_azp_is_rejected if {
	not allow with input.request.method as "GET"
		with input.request.path as "/v1/namespaces/tenant-public/tables"
		with verified_claims as unknown_client
}
