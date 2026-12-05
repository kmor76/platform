# =============================================================================
# Unit-тесты групповых правил политики iceberg.
#
# Запуск (после рендера Helm, потому что iceberg.rego содержит tpl-выражения):
#
#   helm template core-umbrella deploy/core \
#     -f deploy/core/values.local.yaml --show-only templates/opa/opa.yaml \
#     | python3 -c '...' > /tmp/iceberg.rego
#   opa test /tmp/iceberg.rego deploy/core/files/opa/iceberg_test.rego
#
# Проверяется только авторизация по группам/методам. Реальную проверку
# подписи JWT и загрузку JWKS тестируйте в кластере: http.send и JWKS
# Keycloak здесь не мокаются.
# =============================================================================

package iceberg

import future.keywords.if

# tenant-member: чтение и запись.
test_member_can_read if {
	allow with input.request.method as "GET"
		with input.request.path as "/v1/config"
		with verified_claims as {"iss": issuer, "azp": client_id, "groups": ["tenant-member"]}
}

test_member_can_write if {
	allow with input.request.method as "POST"
		with input.request.path as "/v1/namespaces"
		with verified_claims as {"iss": issuer, "azp": client_id, "groups": ["tenant-member"]}
}

# tenant-consumer: только чтение.
test_consumer_can_read if {
	allow with input.request.method as "GET"
		with input.request.path as "/v1/namespaces"
		with verified_claims as {"iss": issuer, "azp": client_id, "groups": ["tenant-consumer"]}
}

test_consumer_cannot_write if {
	not allow with input.request.method as "POST"
		with input.request.path as "/v1/namespaces"
		with verified_claims as {"iss": issuer, "azp": client_id, "groups": ["tenant-consumer"]}
}

# tenant2-* работает по тем же суффиксам.
test_tenant2_member_can_write if {
	allow with input.request.method as "DELETE"
		with input.request.path as "/v1/namespaces/tenant2/tables/t"
		with verified_claims as {"iss": issuer, "azp": client_id, "groups": ["tenant2-member"]}
}

# Неизвестная группа и отсутствие групп.
test_unknown_group_cannot_read if {
	not allow with input.request.method as "GET"
		with input.request.path as "/v1/config"
		with verified_claims as {"iss": issuer, "azp": client_id, "groups": ["platform-admin"]}
}

test_no_groups_cannot_read if {
	not allow with input.request.method as "GET"
		with input.request.path as "/v1/config"
		with verified_claims as {"iss": issuer, "azp": client_id}
}

# OPTIONS разрешён без токена.
test_options_without_token if {
	allow with input.request.method as "OPTIONS"
		with input.request.path as "/v1/config"
}

# Метод вне allowed_methods запрещён даже валидному member.
test_propfind_denied if {
	not allow with input.request.method as "PROPFIND"
		with input.request.path as "/v1/config"
		with verified_claims as {"iss": issuer, "azp": client_id, "groups": ["tenant-member"]}
}

# Без токена — 401.
test_status_401_without_token if {
	status_code == 401 with input.request.method as "GET"
		with input.request.path as "/v1/config"
		with verified_claims as {}
}

# Валидный токен, но нет прав — 403.
test_status_403_for_consumer_write if {
	status_code == 403 with input.request.method as "POST"
		with input.request.path as "/v1/namespaces"
		with verified_claims as {"iss": issuer, "azp": client_id, "groups": ["tenant-consumer"]}
}
