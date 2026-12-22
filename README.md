# Lakehouse Platform

Платформа для построения **lakehouse в парадигме Data Mesh** на Kubernetes.
Общие сервисы (`core`) предоставляют каталог Iceberg, S3-хранилище, LDAP,
Keycloak и авторизационный gateway; каждый тенант (`tenant`) получает
изолированный namespace с ноутбуками, SQL-движком и OIDC-gateway.

Развёртывание и жизненный цикл ресурсов построены по GitOps-модели: ArgoCD
применяет umbrella-чарты, а онбординг тенантов и пользователей выполняется
контроллерами по декларациям из репозитория.

## Архитектура

```text
                         ┌──────────────────── core ────────────────────┐
                         │                                              │
  Keycloak ◄──LDAP───────┤ OpenLDAP (+ phpLDAPadmin)                    │
     │  (OIDC / JWT)     │ PostgreSQL (БД Keycloak и Iceberg metastore) │
     │                   │ SeaweedFS (S3-совместимый warehouse)        │
     ▼                   │ Iceberg REST metastore                       │
  APISIX + OPA ◄─────────┤                                              │
     │                   │ tenant-onboarding-manager (CronJob)          │
     ▼                   │ user-onboarding-manager (PlatformUser CRD)   │
  Iceberg REST /v1       │ starrocks-operator (opt-in, cluster-wide)    │
                         └──────────────────────────────────────────────┘
                                      ▲
                                      │ REST / OIDC / S3 / LDAP
                         ┌──────── tenant ─────────┐
                         │ JupyterHub              │
                         │ oauth2-proxy + demo     │
                         │ StarRocks (opt-in)      │
                         │ CloudBeaver (opt-in)    │
                         │ Spark RBAC              │
                         └─────────────────────────┘
```

- **Один `core`** обслуживает каталог, S3, LDAP, SSO и онбординг.
- **Тенантов может быть много**: каждый — отдельный экземпляр `deploy/tenant`
  со своим `common.name`, namespace и OIDC-клиентом.
- В одном кластере можно развернуть несколько экземпляров `core` и `tenant`
  одновременно, в том числе из разных веток git.

## Компоненты

### `core` — общие сервисы

| Компонент | Назначение |
|---|---|
| **SeaweedFS** | S3-совместимое хранилище; бакеты тенантов и warehouse |
| **OpenLDAP** + phpLDAPadmin | каталог пользователей и групп, веб-панель для проверки |
| **Keycloak** + PostgreSQL | OIDC-провайдер; LDAP-федерация read-only, claim `groups` в JWT |
| **Iceberg REST metastore** | REST-каталог `lakehouse` (OCI-чарт из GHCR) |
| **APISIX + OPA** | gateway перед Iceberg REST; проверка JWT Keycloak и tenant-scoped RBAC |
| **tenant-onboarding-manager** | CronJob: по лейблу namespace создаёт LDAP-группы, S3-бакеты, IAM-группы/policy, Iceberg namespaces, OIDC-клиента, SQL для StarRocks |
| **user-onboarding-manager** | контроллер CRD `PlatformUser`: LDAP-учётка, членства, S3 IAM-пользователь, access key и Secret с кредами |
| **starrocks-operator** | opt-in cluster-wide оператор StarRocks (CRD `StarRocksCluster`) |

### `tenant` — окружение тенанта

| Компонент | Назначение |
|---|---|
| **JupyterHub** | ноутбуки с PySpark + Iceberg; вход напрямую через Keycloak |
| **oauth2-proxy** | OIDC forward-auth для demo-сервиса и будущих приложений тенанта |
| **StarRocks** (opt-in) | SQL-движок по Iceberg: `shared-nothing` (FE+BE) или `shared-data` (FE+CN + S3 SeaweedFS); LDAP-аутентификация и TLS MySQL-протокола |
| **CloudBeaver CE** (opt-in) | веб-SQL-клиент за forward-auth |
| **Spark RBAC** | ServiceAccount и Role/RoleBinding для Spark-on-Kubernetes |
| **demo-сервис** | `http-https-echo` за oauth2-proxy для проверки входа и заголовков |

## Онбординг тенанта и RBAC

### Тенант

Namespace тенанта получает лейбл `tenant.platform/tenant=true`.
`tenant-onboarding-manager` в `core` при очередном запуске CronJob
идемпотентно создаёт:

1. LDAP-группы `<tenant>-admin`, `<tenant>-member`, `<tenant>-consumer`;
2. S3-бакеты `<tenant>-private` и `<tenant>-public`;
3. IAM-группы и policy для SeaweedFS (технические S3-пользователи — по
   необходимости для StarRocks);
4. Iceberg namespaces `<tenant>-private` и `<tenant>-public` с `location`
   на соответствующие бакеты;
5. OIDC-клиента тенанта в Keycloak;
6. сервисные клиенты Keycloak для StarRocks и SQL для LDAP-синхронизации
   (если включены в tenant-чарте).

Статус онбординга пишется в аннотации namespace:
`tenant.platform/onboarding-status: ready|failed|in-progress` и отдельные
`onboarding-*`-аннотации по шагам.

### Пользователи

Пользователи описываются CRD `PlatformUser` в
`live/<cluster>/<core>/users/` и синкаются Application `<core>-users` в
namespace `<core>-users`. Контроллер `user-onboarding-manager` создаёт:

- LDAP-учётку `uid=<uid>,ou=users,<base>`;
- членства в LDAP-группах `<tenant>-<role>`;
- IAM-пользователя SeaweedFS, членства в IAM-группах и access key;
- Secret `platform-user-<uid>` с LDAP- и S3-кредами.

> Пользователь становится `Ready` только после развёртывания тенанта и
> создания его LDAP-групп: `user-onboarding-manager` добавляет членство в
> группы, которые создаёт `tenant-onboarding-manager`.

### Матрица доступа Iceberg

OPA проверяет JWT Keycloak (подпись, `iss`, `aud`, `azp`, `groups`) и путь
запроса. Хардкода тенантов нет: тенант выводится из суффикса группы.

| JWT-группа | `<tenant>-private` | `<tenant>-public` | Другие тенанты |
|---|---|---|---|
| `platform-admin` | lifecycle namespace | lifecycle namespace | lifecycle namespace |
| `<tenant>-admin` | RW | RW | — |
| `<tenant>-member` | RW | RW | — |
| `<tenant>-consumer` | — | R | — |

- `platform-admin` управляет namespace (create/drop/properties), но не читает
  данные тенантов.
- `rename` и `transactions/commit` запрещены: цель операции находится в body и
  не может быть проверена OPA.
- Подробная схема и правила — [`docs/iceberg-rbac.md`](docs/iceberg-rbac.md).

## Данные и Iceberg

- Каталог: `lakehouse` (REST, за APISIX/OPA, JWT Keycloak).
- Namespace'ы тенанта: `<tenant>-private` и `<tenant>-public`.
- Хранение: S3-бакеты `<tenant>-private` и `<tenant>-public` в SeaweedFS.
- Таблицы создаются с **явным `LOCATION`** в бакете тенанта: текущий
  `JdbcCatalog` метастора не использует `location` namespace'а для таблиц без
  `LOCATION`.
- Spark и StarRocks работают с одними и теми же Iceberg-таблицами через REST
  каталог; примеры — в `images/singleuser-pyspark-iceberg/examples/`.
- S3-креды пользователей выдаются через `PlatformUser`; для StarRocks
  `shared-data` и Iceberg-каталога технические S3-креды создаёт
  `tenant-onboarding-manager`.

## Структура репозитория

```text
.
├── QUICKSTART.md                 # пошаговое развёртывание core + tenant
├── deploy/
│   ├── core/                     # umbrella-чарт общих сервисов
│   ├── tenant/                   # umbrella-чарт окружения тенанта
│   ├── users/                    # инструкция и пример PlatformUser
│   └── README.md                 # устройство umbrella-чартов и values
├── live/                         # оверлеи конкретных инстансов
│   ├── cluster1/
│   │   ├── core/values.local.yaml
│   │   ├── core/users/           # PlatformUser этого core
│   │   └── tenant/values.local.yaml
│   └── cluster2/                 # пример multi-core / multi-tenant
├── images/
│   ├── singleuser-pyspark-iceberg/   # образ JupyterHub: PySpark + Iceberg
│   ├── tenant-onboarding-manager/    # контроллер онбординга тенантов
│   └── user-onboarding-manager/      # контроллер PlatformUser
├── docs/
│   └── iceberg-rbac.md           # RBAC-модель и матрица доступа
└── .github/workflows/images.yaml # сборка и публикация образов
```

## Развёртывание

Подробная пошаговая инструкция — [`QUICKSTART.md`](QUICKSTART.md).
Кратко:

1. В кластере должны быть установлены **ArgoCD** и **ingress-nginx**.
2. Оверлеи инстансов лежат в `live/<cluster>/<name>/values.local.yaml`
   (папка = `common.name`). Для `cluster1` уже настроены `core` и `tenant`,
   включая StarRocks, CloudBeaver и пользователей.
3. Root-приложения создаются через ArgoCD CLI (в Docker) с передачей values с
   диска через `--values-literal-file`; статусы развёртывания удобно смотреть
   в ArgoCD UI.
4. После развёртывания `tenant` `tenant-onboarding-manager` создаёт ресурсы
   тенанта, затем `user-onboarding-manager` доводит `PlatformUser` до
   `Ready=True`.

Устройство чартов, смена версий и добавление новых приложений описаны в
[`deploy/README.md`](deploy/README.md),
[`deploy/core/DEPLOYMENT.md`](deploy/core/DEPLOYMENT.md) и
[`deploy/tenant/README.md`](deploy/tenant/README.md).

## Документация

- [`QUICKSTART.md`](QUICKSTART.md) — развёртывание `core` и `tenant`, проверка
  LDAP через phpLDAPadmin, вход в JupyterHub и проверка ноутбука
  `spark-starrocks-iceberg.ipynb`.
- [`deploy/README.md`](deploy/README.md) — umbrella-чарты, values и добавление
  новых Helm-чартов.
- [`deploy/core/README.md`](deploy/core/README.md),
  [`deploy/core/DEPLOYMENT.md`](deploy/core/DEPLOYMENT.md) — `core`: сервисы,
  APISIX/OPA, Keycloak/LDAP, онбординг, миграции.
- [`deploy/tenant/README.md`](deploy/tenant/README.md),
  [`deploy/tenant/onboarding.md`](deploy/tenant/onboarding.md) — `tenant`:
  JupyterHub, oauth2-proxy, StarRocks, CloudBeaver, онбординг.
- [`deploy/users/README.md`](deploy/users/README.md) — GitOps-онбординг
  пользователей через `PlatformUser`.
- [`live/README.md`](live/README.md) — конвенции `live/` и multi-instance.
- [`docs/iceberg-rbac.md`](docs/iceberg-rbac.md) — RBAC-модель Iceberg.
- [`images/singleuser-pyspark-iceberg/README.md`](images/singleuser-pyspark-iceberg/README.md) —
  singleuser-образ и примеры ноутбуков.
- [`images/tenant-onboarding-manager/README.md`](images/tenant-onboarding-manager/README.md),
  [`images/user-onboarding-manager/README.md`](images/user-onboarding-manager/README.md) —
  контроллеры онбординга.

## Особенности dev-стенда

- Стенд работает без TLS; `clientSecret`, пароли и токены передаются по HTTP.
- В `live/cluster1` секреты dev-стенда лежат в git — для реального контура
  используйте Sealed Secrets / External Secrets / приватный репозиторий.
- LDAP-федерация Keycloak read-only: изменения пользователей и групп
  подхватываются через кэш (до ~60 секунд).
- Offboarding тенанта автоматически не выполняется: LDAP-группы, S3-бакеты,
  IAM-объекты и Iceberg namespaces удаляются вручную после архивации данных.
- В tenant отключены NetworkPolicy; для production их нужно настроить.
