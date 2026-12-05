# =============================================================================
# Базовая политика OPA для Iceberg REST API за APISIX.
#
# APISIX-плагин `opa` (см. values/apisix.yaml) на каждый запрос вызывает:
#
#   POST http://opa:8181/v1/data/iceberg
#
# с документом input, содержащим request.method, request.path, headers и т.д.
# Ответ OPA должен быть объектом с полем `allow`. Дополнительно можно вернуть
# `reason` и `status_code` — APISIX отдаст их клиенту при отказе.
#
# Сейчас политика намеренно permissive: она разрешает все стандартные методы
# Iceberg REST API для путей /v1/*, чтобы не ломать Spark/Iceberg-клиентов.
# Это точка расширения для реальной авторизации: JWT/группы Keycloak, роли
# tenant-member/tenant-consumer, ограничения по namespace/table и т.п.
# =============================================================================

package iceberg

import future.keywords.if
import future.keywords.in

default allow := false

# Методы, которые использует Iceberg REST catalog и его клиенты.
allowed_methods := {
    "GET",
    "HEAD",
    "OPTIONS",
    "POST",
    "PUT",
    "PATCH",
    "DELETE",
}

# Разрешаем только Iceberg REST API (маршрут APISIX и так ограничен /v1/*).
allow if {
    input.request.method in allowed_methods
    startswith(input.request.path, "/v1")
}

reason := "request method or path is not allowed by the iceberg OPA policy" if {
    not allow
}

status_code := 403 if {
    not allow
}

# Пример ужесточения до read-only:
#
#   allowed_methods := {"GET", "HEAD", "OPTIONS"}
#
# Пример проверки группы из JWT Keycloak (требует плагина openid-connect
# перед opa, чтобы APISIX провалидировал подпись токена):
#
#   token := io.jwt.decode(input.request.headers.authorization)[1]
#   allow if {
#       input.request.method in {"GET", "HEAD", "OPTIONS"}
#       "tenant-member" in token.groups
#   }
