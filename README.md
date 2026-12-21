# Lakehouse

Предполагается реализовать lakehouse, работающий в парадигме **Data Mesh**.

## Коммунальные сервисы

Lakehouse в k8s namespace `core` содержит коммунальные сервисы:

1. **Iceberg REST metastore** — метастор.
2. **SeaweedFS** — S3-хранилище.
3. **OpenLDAP** — хранилище пользователей и групп.
4. **Keycloak** — OIDC-провайдер. Keycloak получает пользователей и группы из OpenLDAP.
5. **APICIX + OPA** — авторизационный gateway перед метастором.
6. **tenant-onboarding-manager** — CronJob, который по лейблу namespace
   создаёт LDAP-группы, S3-бакеты, IAM-группы/policy и Iceberg namespaces
   тенанта.
7. **user-onboarding-manager** — контроллер GitOps-онбординга пользователей:
   по CRD `PlatformUser` создаёт LDAP-учётку, членства в группах тенантов,
   S3 IAM-пользователя с access key и Secret с обоими наборами кредов.

## Онбординг тенантов и RBAC модель

> **Актуальная реализация.** `tenant-onboarding-manager` в `core` создаёт
> **два бакета на тенанта** — `<tenant>-private` и `<tenant>-public` — и
> Iceberg namespaces с `location` на них. Раздел «Саммари» ниже описывает
> исходный вариант «один бакет = тенант»; он оставлен как анализ ограничений
> каталога, но онбординг теперь использует два бакета.

Тенанты создаются с помощью процедуры онбординга, (приведены примеры для тенанта с именем tenant1)  которая включает в себя:

1. Создание k8s namespace `tenant1`.
2. Развёртывание в k8s namespace через ArgoCD необходимых инструментов, например Jupyter (вход через Keycloak), OIDC-gateway (oauth2-proxy) для защиты веб-сервисов, Spark, Starrocks
3. Создание LDAP-групп тенанта
    1. tenant1-admin - администратор
    2. tenant1-member - разработчик
    3. tenant1-consumer - read only потребитель данных. Группа выдается в том числе для УЗ других тенантов для пользования публичными данными tenant1 
4. Создание двух бакетов тенанта
    1. tenant1-private - частная область тенанта, куда имеют доступ на чтение и запись только обладатели групп tenant1-admin и tenant1-member
    2. tenant1-public - публичная область, где тенант публикует доступные для других тенантов витрины. tenant1-admin и tenant1-member имеют сюда полный доступ, а вот обладатели группы tenant1-consumer имеют доступ только на чтение
5. Создание iceberg namespaces (выполняет глобальная группа platform-admin; тело запроса в OPA не проверяется, поэтому она создаёт только разрешённые имена)
	1. tenant1-private c location в s3 на tenant1-private. OPA обеспечивает сюда полный доступ для членов групп tenant1-admin и tenant1-member
	2. tenant1-public c location в s3 на tenant1-public. OPA обеспечивает сюда полный доступ для членов групп tenant1-admin и tenant1-member и доступ только на чтение для членов группы tenant1-consumer

**Таким образом обеспечивается RBAC модель согласованного доступа для S3 и метастора**

### Онбординг пользователей через GitOps

Пользователь описывается ресурсом `PlatformUser` в `live/<cluster>/<core>/users/`:

```yaml
apiVersion: platform.openlh.dev/v1alpha1
kind: PlatformUser
metadata:
  name: ivanov
spec:
  uid: ivanov
  displayName: Ivan Ivanov
  email: ivanov@example.com
  memberships:
    - tenant: tenant1
      role: member
  credentials:
    mode: generated
```

ArgoCD Application `<core>-users` синкает `live/<cluster>/<core>/users` в namespace
`<core>-users`. Контроллер `user-onboarding-manager`:

1. создаёт `uid=<uid>,ou=users` в OpenLDAP;
2. добавляет пользователя в `<tenant>-{admin,member,consumer}`;
3. создаёт IAM-пользователя SeaweedFS и добавляет его в те же IAM-группы;
4. создаёт один S3 access key;
5. пишет Secret `platform-user-<uid>` с LDAP- и S3-кредами.

Keycloak подхватывает LDAP-пользователя и группы автоматически (read-only
федерация, кэш ≤60 секунд). По умолчанию секреты в git не хранятся:
`mode: generated` генерирует их контроллер, `mode: external` читает
`LDAP_PASSWORD` из SealedSecret/SOPS. `credentials.password` — только для
тестовых сценариев: это plaintext в git. `credentials.s3ReuseLdapCredentials`
включает тестовый режим, где S3 AccessKeyId = uid, а SecretAccessKey = пароль.
Подробности — `deploy/users/README.md`,
`images/user-onboarding-manager/README.md`.

---

## Саммари обсуждения: архитектура и RBAC

Ниже — итоги обсуждения модели выше. Это не замена разделу «Онбординг
тенантов и RBAC модель», а уточнение того, что нужно учесть при реализации.

### Жёсткие ограничения

- один метастор (один REST-каталог);
- один S3-сервис (SeaweedFS);
- **один тенант = один бакет** — исходное требование; в актуальной
  реализации онбординга используется два бакета
  (`<tenant>-private`/`<tenant>-public`, см. врезку выше);
- датапродукт = тенант (публичная область бакета тенанта);
- потребитель может использовать любой Iceberg-движок: Spark, Trino,
  StarRocks, PyIceberg, Flink и т.п.;
- тенантов может быть много (пример: 100), у одного потребителя может быть
  20 грантов на публичные датапродукты других тенантов.

### Ключевой вывод

S3 легко хранит N бакетов; ограничение — каталог. В текущем образе
(`iceberg-rest-fixture` / `JdbcCatalog`):

- у каталога один `CATALOG_WAREHOUSE`;
- `location` namespace'а сохраняется, но **не используется** при создании
  таблиц: `defaultWarehouseLocation` = `<warehouse>/<namespace>/<table>`;
- `spark.sql.catalog.*.warehouse` на клиенте не меняет размещение таблиц —
  сервер его игнорирует;
- сервер обслуживает один каталог; `{prefix}` не даёт отдельный warehouse.

Следствие: «один бакет на тенанта» + «один каталог» + «таблица без `LOCATION`
попадает в бакет тенанта» в текущем виде несовместимы. Нужна доработка
каталога либо явный `LOCATION` в каждом DDL.

### Рассмотренные варианты

| Вариант | 1 бакет = тенант | Потребителю 1 каталог | Default location в бакете тенанта | Изоляция | Сложность |
|---|---|---|---|---|---|
| Каталог на тенанта | да | нет: 20 каталогов/URI/кредов | да | сильная | высокая для потребителя |
| Один каталог + explicit `LOCATION` | да | да | нет: нужен `LOCATION` в каждом `CREATE TABLE` | средняя | средняя, хрупкая |
| Один каталог + namespace-location-aware каталог | да | да | да | средняя/сильная | средняя: кастомный каталог |
| Один shared bucket + префиксы `tenantN/...` | нет | да | да | средняя | низкая |

**Рекомендуемый вариант — третий**: один общий REST-каталог, но каталог
учитывает `location` namespace'а.

### Рекомендуемая схема

#### Каталог и namespace'ы

- Один REST-каталог `lakehouse`.
- Namespace'ы: `tenantN-private`, `tenantN-public`.
  - OPA проверяет именно эти имена; в Spark/Trino hyphen-имена нужно
    квотировать.
- Location namespace'ов:
  - `tenantN-private` → `s3://tenantN/private`
  - `tenantN-public` → `s3://tenantN/public`
- Бакет на тенанта: `tenantN`, префиксы `private/`, `public/`.
- Таблица без `LOCATION` автоматически ложится в namespace location.
- Потребитель использует **один** каталог и 20 namespace'ов, а не 20
  каталогов:

```sql
SELECT * FROM lakehouse."tenant1-public".sales;
SELECT * FROM lakehouse.tenant2_public.orders;
```

#### Доработка метастора (критично)

Нужен `TenantJdbcCatalog` — наследник `JdbcCatalog` или wrapper, который:

1. В `defaultWarehouseLocation` берёт `location` из metadata namespace:
   `namespace.location + "/" + table`, а не
   `<CATALOG_WAREHOUSE>/<namespace>/<table>`.
2. Валидирует, что все пути таблицы находятся под namespace location:
   `createTable.location`, `registerTable.metadata-location`, `set-location`,
   `write.data.path`, `write.metadata.path`, `add-snapshot.manifest-list`.
   Если путь вне namespace location — reject.
3. Подключается через `catalog-impl` в образе метастора
   (`CATALOG_CATALOG__IMPL`).

Это engine-agnostic: любой движок работает со стандартным REST + S3, а сервер
сам следит, чтобы таблица тенанта не оказалась в чужом бакете. Заодно это
снимает необходимость парсить тело запроса в APISIX/OPA ради проверки
`location`.

Альтернатива без патча — explicit `LOCATION` + OPA body inspection. Но для
«любого движка» и 100 тенантов это хуже: пользователь может забыть `LOCATION`,
а штатный APISIX OPA plugin тело запроса не передаёт.

#### RBAC в OPA

OPA связывает группу пользователя с тенантом и проверяет namespace из пути
запроса. Хардкода тенантов нет: тенант выводится из суффикса группы.

| Группа | Доступ |
|---|---|
| `<tenant>-admin` | read/write в `<tenant>-private` и `<tenant>-public` |
| `<tenant>-member` | read/write в `<tenant>-private` и `<tenant>-public` |
| `<tenant>-consumer` | read-only в `<tenant>-public` |
| `platform-admin` | создание/drop namespace и изменение properties; доступа к данным тенантов нет |

- Пользователь с `tenant2-member` + `tenant1-consumer` получает read/write
  в namespace тенанта `tenant2` и read в `tenant1-public`. Права объединяются
  по группам.
- `tenantN-consumer` не даёт write: `POST/PUT/DELETE` в namespace запрещены.
- `POST /v1/namespaces/{ns}/tables/{t}/plan` — read-only операция, она
  разрешается read-гранту (важно для server-side planning).
- `POST /v1/tables/rename`, `POST /v1/namespaces/{ns}/tables/rename`,
  `POST /v1/namespaces/{ns}/views/rename` и `POST /v1/transactions/commit`
  запрещены: цель находится в body и не может быть проверена.
- `GET /v1/namespaces` показывает имена всех namespace, включая private.
  Это осознанно принятая утечка (фильтрация ответа в OPA невозможна).

Создание namespace (`POST /v1/namespaces`) разрешено только глобальной группе
`platform-admin`. APISIX OPA-плагин не передаёт тело запроса, поэтому имя из
body не проверяется: `platform-admin` — доверенная группа, которая создаёт
только `<tenant>-private` и `<tenant>-public`. Любой другой namespace будет
недоступен тенантам, потому что доступ проверяется по точному имени. Для
жёсткой проверки имени при создании нужен body-aware слой (Lua-мост в
APISIX или создание namespace вне gateway).

Схема модели: [`docs/iceberg-rbac.svg`](docs/iceberg-rbac.svg), редактируемая
версия для draw.io: [`docs/iceberg-rbac.drawio`](docs/iceberg-rbac.drawio),
описание и матрица доступа: [`docs/iceberg-rbac.md`](docs/iceberg-rbac.md).

#### S3 и креды

- Бакет `tenantN`, префиксы `private/`, `public/`.
- Writer key: `Read/Write/List` на `tenantN/private/*` и `tenantN/public/*`.
- Consumer key: `Read/List` на `tenantN/public/*`.
- Потребитель tenant2 с 20 грантами: **один** ключ с read на 20
  `tenantM/public/*`. Это 20 префиксов, а не 20 каталогов.
- Если гранты выдаются конкретным пользователям, а не тенанту целиком, одного
  ключа на тенант недостаточно: нужны per-user ключи или credential
  vending/STS. Иначе все пользователи tenant2 получат read на все
  public-префиксы, даже если группа выдана не всем.
- `include-credentials=true` в каталоге включать нельзя: иначе сервер начнёт
  отдавать клиентам свой широкий S3-ключ.

#### Движки

Схема работает для любого движка с Iceberg REST:

- **Spark**: один каталог `lakehouse`, `type=rest`, `uri=<...>/v1`,
  `io-impl=org.apache.iceberg.aws.s3.S3FileIO`, `s3.*`; `warehouse` можно не
  задавать или задать нейтральный — реальные location приходят из каталога.
- **Trino / StarRocks**: один Iceberg REST catalog, схемы `"tenantN-public"`.
- **PyIceberg**: `load_catalog("lakehouse", type="rest", uri=..., **s3)`.

Никаких 20 каталогов и 20 наборов кредов.

### Что нужно доработать/учесть

1. **`TenantJdbcCatalog`** — namespace location и валидация путей (см. выше).
2. **OPA**:
   - `POST /v1/tables/rename`, `POST /v1/transactions/commit` и
     `POST /v1/namespaces/{ns}/tables|views/rename` — цель в body, поэтому
     запрещены целиком.
   - `POST /v1/namespaces` разрешён только `platform-admin`; имя из body не
     проверяется (APISIX не передаёт body). Для жёсткой проверки имени нужен
     body-aware слой.
   - `DELETE ...?purgeRequested=true` — запретить тенантам, оставить
     `platform-admin`/`<tenant>-admin`: иначе crafted manifest может удалить
     чужие файлы admin-ключом.
   - `GET /v1/namespaces` — покажет все `<tenant>-*`, включая private. Либо
     принять утечку имён, либо фильтровать ответ отдельным прокси.
3. **S3**:
   - генерация buckets/prefixes/identity actions из реестра тенантов;
   - обновление грантов (добавление/отзыв) и перезагрузка конфигурации S3;
   - при частых изменениях грантов — bucket policies или credential vending.
4. **Сеть**: NetworkPolicy, чтобы тенанты ходили только через APISIX/OPA, а
   метастор был доступен только APISIX/OPA.
5. **Онбординг**: генератор, который создаёт namespace/бакет/группы/ключи/
   OPA data из одного описания тенанта.

### Остаточные риски и ограничения

- Метастор остаётся с admin-ключом ко всем бакетам: компрометация сервера —
  общий риск. Валидация location не даёт использовать его для записи вне
  namespace, но не отменяет blast radius.
- `GET /v1/namespaces` в одном каталоге раскрывает имена всех namespace'ов.
- `rename`/`transactions` запрещены, но `POST /v1/namespaces` без body-aware
  слоя позволяет `platform-admin` создать namespace с любым именем; такой
  namespace будет недоступен тенантам, но останется в каталоге.
- `DROP ... PURGE` и crafted manifest'ы: purge должен быть админским.
- Per-user S3 RBAC без per-user ключей/credential vending невозможен.
- Кастомный каталог — это код, который нужно поддерживать при обновлении
  Iceberg.

### Открытые вопросы

- `tenantN-consumer` выдаётся тенанту целиком или отдельным пользователям?
  От этого зависит, достаточно ли одного S3-ключа на тенант.
- Допустима ли утечка имён namespace'ов через `GET /v1/namespaces`?
- Нужны ли тенантам `rename`, multi-table transactions, `CREATE NAMESPACE`,
  или это операции `platform-admin`?
- Согласны ли вы поддерживать кастомный `TenantJdbcCatalog`?

### Примечание к разделу выше

В п. 5.1, вероятно, опечатка: у namespace `tenant1-private` location указан
`tenant1/public`; по смыслу должен быть `tenant1/private`.


