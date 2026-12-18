# RBAC-модель Iceberg: два тенанта

Схема показывает одну и ту же политику OPA на примере двух тенантов —
`tenant` и `tenant2`. Хардкода тенантов в политике нет: тенант выводится из
суффикса JWT-группы, а namespace — из пути запроса.

`tenant`/`tenant2` здесь — только примеры имён. Деплой `core` создаёт в LDAP
лишь глобальную `platform-admin`; tenant-группы заводит
`tenant-onboarding-manager`, пользователей и членства — `user-onboarding-manager`
из манифестов `PlatformUser`.

![RBAC-модель Iceberg](iceberg-rbac.png)

Векторная версия: [iceberg-rbac.svg](iceberg-rbac.svg).

Редактируемая версия для draw.io / diagrams.net: [iceberg-rbac.drawio](iceberg-rbac.drawio).

## Матрица доступа

`RW` — чтение и запись, `R` — только чтение, `L` — lifecycle namespace
(create / drop / properties), `—` — доступ запрещён.

| JWT-группа | `tenant-private` | `tenant-public` | `tenant2-private` | `tenant2-public` |
|---|---|---|---|---|
| `platform-admin` | L | L | L | L |
| `tenant-admin` | RW | RW | — | — |
| `tenant-member` | RW | RW | — | — |
| `tenant-consumer` | — | R | — | — |
| `tenant2-admin` | — | — | RW | RW |
| `tenant2-member` | — | — | RW | RW |
| `tenant2-consumer` | — | — | — | R |

## Правила

- `<tenant>-admin` и `<tenant>-member` читают и пишут только в
  `<tenant>-private` и `<tenant>-public`.
- `<tenant>-consumer` читает только `<tenant>-public`; private и запись
  запрещены.
- Пользователь может состоять в нескольких группах: права объединяются.
  Например, `tenant2-member` + `tenant-consumer` получает RW в namespace
  тенанта `tenant2` и R в `tenant-public`.
- `platform-admin` — глобальная группа. Она создаёт, удаляет и меняет
  properties namespace, но не читает данные тенантов.
- Любой namespace другого тенанта запрещён: `tenant-member` не может
  обратиться к `tenant2-*` и наоборот.
- Вложенные namespace (`%1F`) не совпадают с `<tenant>-private|public` и
  запрещены.
- `POST /v1/namespaces` разрешён только `platform-admin`. APISIX OPA-плагин
  не передаёт тело запроса, поэтому имя из body не проверяется; тенантам
  namespace с неправильным именем всё равно недоступен.
- `POST .../tables/{table}/plan` считается чтением.
- `rename` и `transactions/commit` запрещены: цель находится в body и не
  может быть проверена.
- `GET /v1/namespaces` и `GET /v1/config` доступны любому пользователю с
  известной группой. Список namespace раскрывает имена всех тенантов — это
  осознанно принятая утечка.

## Если пользователь читает чужой public namespace

OPA доверяет claim `groups` из проверенного JWT. Если `tenant-member`
читает `tenant2-public`, сначала проверьте токен: возможно, в нём есть
`tenant2-consumer`. Это не ошибка политики — значит, пользователь состоит
в этой группе в LDAP/Keycloak.

Проверка claim:

```bash
TOKEN=... # access_token из Keycloak
echo "$TOKEN" | cut -d. -f2 | tr '_-' '/+' | base64 -d 2>/dev/null | jq '.groups'
```

Если в `groups` есть лишняя `<other>-consumer`, исправьте членство в
LDAP/Keycloak и подождите `maxLifespan` LDAP-кеша Keycloak (60 секунд).
Ноутбук `iceberg-tenant-rbac.ipynb` проверяет точный набор групп у демо-
пользователей и падает с понятной ошибкой, если появилась лишняя группа.

Политика: [`deploy/core/files/opa/iceberg.rego`](../deploy/core/files/opa/iceberg.rego).
Тесты: [`deploy/core/files/opa/iceberg_test.rego`](../deploy/core/files/opa/iceberg_test.rego)
и ноутбуки
[`images/singleuser-pyspark-iceberg/examples/iceberg-tenant-rbac.ipynb`](../images/singleuser-pyspark-iceberg/examples/iceberg-tenant-rbac.ipynb)
(REST) и
[`images/singleuser-pyspark-iceberg/examples/iceberg-spark-tenant-rbac.ipynb`](../images/singleuser-pyspark-iceberg/examples/iceberg-spark-tenant-rbac.ipynb)
(Spark SQL, создание/чтение таблиц двумя пользователями).
