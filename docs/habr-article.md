# Lakehouse в парадигме Data Mesh на Kubernetes: один core, много тенантов, GitOps и RBAC

Когда команд становится больше одной, «общий Spark-кластер и S3-бакет на всех» быстро превращается в проблему: непонятно, кому принадлежат таблицы, кто и что может читать, как выдать новому проекту изолированное окружение и не раздать лишние права. Хочется self-service: пользователь приходит с декларацией, платформа сама создаёт учётку, группы, бакеты, каталог и ноутбук, а права на уровне данных проверяются единообразно.

В этой статье описан открытый проект **Lakehouse Platform** — набор Helm-чартов, контроллеров и образов для развёртывания lakehouse на Kubernetes. Он не претендует на роль готового коммерческого продукта, но показывает, как из открытых компонентов собрать цельную платформу: каталог Iceberg, S3-хранилище, SSO через Keycloak, ноутбуки JupyterHub, SQL-движок StarRocks, GitOps-развёртывание через ArgoCD и авторизацию на OPA.

## Проблема и требования

Типичный набор требований к аналитической платформе на несколько команд выглядит так:

- **Изоляция.** У каждой команды (тенанта) свои namespace в каталоге, свои бакеты, свои пользователи и своя квота внимания.
- **Единый каталог.** Spark, StarRocks и BI-инструменты должны видеть одни и те же Iceberg-таблицы, а не копии данных.
- **Единый вход.** Пользователь один раз аутентифицируется в Keycloak и получает доступ к ноутбукам, SQL-клиенту и REST-каталогу.
- **Декларативный онбординг.** Новый тенант или пользователь — это изменение в git-репозитории, а не череда ручных действий в консоли.
- **Понятная модель прав.** Права должны выводиться из групп пользователя, а не задаваться отдельно в каждом сервисе.

Платформа строится вокруг двух типов инстансов: **`core`** с общими сервисами и **`tenant`** с окружением конкретной команды. В одном Kubernetes-кластере может быть несколько экземпляров и `core`, и `tenant`, в том числе развёрнутых из разных git-веток. Устройство чартов при этом не зависит от количества инстансов: конкретика вынесена в оверлеи `live/`.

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

`core` предоставляет общие сервисы, `tenant` — рабочее место команды. Связь между ними идёт по стандартным протоколам: OIDC для аутентификации, REST для каталога, S3 для данных, LDAP для пользователей и групп. Никаких проприетарных протоколов или общей базы между тенантами.

### Компоненты `core`

| Компонент | Назначение |
|---|---|
| **SeaweedFS** | S3-совместимое хранилище: бакеты тенантов и warehouse |
| **OpenLDAP** + phpLDAPadmin | каталог пользователей и групп, веб-панель для проверки |
| **Keycloak** + PostgreSQL | OIDC-провайдер; LDAP-федерация read-only, claim `groups` в JWT |
| **Iceberg REST metastore** | REST-каталог `lakehouse` (OCI-чарт из GHCR) |
| **APISIX + OPA** | gateway перед Iceberg REST; проверка JWT и tenant-scoped RBAC |
| **tenant-onboarding-manager** | CronJob: по лейблу namespace создаёт LDAP-группы, S3-бакеты, IAM-политики, Iceberg namespaces, OIDC-клиента и SQL для StarRocks |
| **user-onboarding-manager** | контроллер CRD `PlatformUser`: LDAP-учётка, членства, S3-пользователь и Secret с кредами |
| **starrocks-operator** | opt-in cluster-wide оператор StarRocks (CRD `StarRocksCluster`) |

### Окружение `tenant`

| Компонент | Назначение |
|---|---|
| **JupyterHub** | ноутбуки с PySpark + Iceberg; вход напрямую через Keycloak |
| **oauth2-proxy** | OIDC forward-auth для demo-сервиса и приложений тенанта |
| **StarRocks** (opt-in) | SQL-движок по Iceberg: `shared-nothing` (FE+BE) или `shared-data` (FE+CN + S3 SeaweedFS); LDAP-аутентификация и TLS MySQL-протокола |
| **CloudBeaver CE** (opt-in) | веб-SQL-клиент за forward-auth |
| **Spark RBAC** | ServiceAccount и Role/RoleBinding для Spark-on-Kubernetes |
| **demo-сервис** | `http-https-echo` за oauth2-proxy для проверки входа и заголовков |

## GitOps и онбординг

Развёртывание устроено по модели app-of-apps. Root-приложение ArgoCD смотрит на umbrella-чарт `deploy/core` или `deploy/tenant`, а тот создаёт дочерние `Application` для отдельных сервисов. Порядок установки задаётся sync-wave: сначала базы и LDAP, затем Keycloak, каталог, gateway и контроллеры онбординга.

Конфигурация конкретного инстанса лежит в `live/<cluster>/<instance>/values.local.yaml`. Имя папки совпадает с `common.name` и определяет namespace, имя `AppProject`, префикс релизов и хосты. Например, в репозитории есть стенд `cluster1` с одним `core` и одним `tenant` и пример `cluster2` с двумя `core` и четырьмя `tenant` — это демонстрирует, что платформа не привязана к «одному core на кластер».

Пользователи описываются CRD `PlatformUser` в каталоге `live/<cluster>/<core>/users/` и синкаются отдельным приложением `<core>-users`:

```yaml
apiVersion: platform.openlh.dev/v1alpha1
kind: PlatformUser
metadata:
  name: vasyavasin
spec:
  uid: vasyavasin
  displayName: Vasya Vasin
  email: vasyavasin@example.com
  memberships:
    - tenant: tenant
      role: consumer
  credentials:
    mode: generated
  deletionPolicy: Disable
```

Контроллер `user-onboarding-manager` создаёт LDAP-учётку, добавляет её в группы `<tenant>-<role>`, заводит IAM-пользователя SeaweedFS с access key и складывает сгенерированные креды в Secret `platform-user-<uid>`. Пароли и ключи не нужно хранить в git: их можно либо сгенерировать, либо подставить из внешнего Secret.

Онбординг тенанта выполняет `tenant-onboarding-manager` — CronJob в `core`. Он находит namespace с лейблом `tenant.platform/tenant=true` и идемпотентно создаёт:

1. LDAP-группы `<tenant>-admin`, `<tenant>-member`, `<tenant>-consumer`.
2. S3-бакеты `<tenant>-private` и `<tenant>-public`.
3. IAM-группы и managed policy для SeaweedFS; при необходимости — технического пользователя для StarRocks.
4. Iceberg namespaces `<tenant>-private` и `<tenant>-public` с `location` на соответствующие бакеты.
5. OIDC-клиента тенанта в Keycloak.
6. Сервисные клиенты Keycloak для StarRocks и SQL для LDAP-синхронизации пользователей StarRocks.

Статус пишется в аннотации namespace: `tenant.platform/onboarding-status: ready|failed|in-progress` и отдельные `onboarding-*`-аннотации по шагам. Повторный запуск сверяет состояние и дозавершает недостающие шаги, поэтому ручное удаление OIDC-клиента или S3-бакета не остаётся незамеченным.

Есть важная зависимость порядка: пользователь становится `Ready`, только когда тенант развёрнут и его LDAP-группы созданы. `user-onboarding-manager` ждёт группы, которые появляются после онбординга тенанта, — это нормальное состояние при первичном развёртывании.

## Авторизация Iceberg через OPA

Доступ к REST-каталогу идёт через APISIX, который на каждый запрос вызывает OPA-плагин. Политика проверяет:

- подпись JWT по JWKS Keycloak;
- `iss`, `aud` и `azp` (включая per-tenant сервисные клиенты StarRocks);
- claim `groups` и путь запроса.

Хардкода тенантов в политике нет: тенант выводится из суффикса группы (`<tenant>-admin`, `<tenant>-member`, `<tenant>-consumer`), а namespace — из пути запроса. Фрагмент логики выглядит так:

```rego
tenant_groups := norm_groups - {"platform-admin"}

role_of_group(group) := "admin" if endswith(group, "-admin")
role_of_group(group) := "member" if endswith(group, "-member")
role_of_group(group) := "consumer" if endswith(group, "-consumer")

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
```

Итоговая матрица доступа:

| JWT-группа | `<tenant>-private` | `<tenant>-public` | Другие тенанты |
|---|---|---|---|
| `platform-admin` | lifecycle namespace | lifecycle namespace | lifecycle namespace |
| `<tenant>-admin` | RW | RW | — |
| `<tenant>-member` | RW | RW | — |
| `<tenant>-consumer` | — | R | — |

Несколько осознанных решений стоит проговорить отдельно:

- **`platform-admin` управляет жизненным циклом namespace** (create/drop/properties), но не получает доступа к данным тенантов. Это разделение ролей платформенного администратора и владельца данных.
- **`rename` и `transactions/commit` запрещены.** Цель операции находится в теле запроса, а OPA-плагин APISIX не передаёт тело, поэтому проверить её невозможно. Запрет целиком безопаснее, чем пытаться угадать намерения по пути.
- **Вложенные namespace запрещены.** Iceberg кодирует разделитель как `%1F`; такие имена не совпадают с `<tenant>-private|public` и отклоняются.
- **`POST /v1/namespaces` доступен только `platform-admin`.** Имя из body не проверяется, но любой namespace с «неправильным» именем всё равно недоступен тенантам, так как доступ проверяется по точному имени.
- **`GET /v1/namespaces` и `GET /v1/config` доступны любому пользователю с известной группой.** Список namespace раскрывает имена всех тенантов — это осознанно принятая утечка, а не ошибка.

Подробная схема с примером двух тенантов и правила описаны в `docs/iceberg-rbac.md`, политика — в `deploy/core/files/opa/iceberg.rego`, тесты — в `iceberg_test.rego` и в ноутбуках, проверяющих RBAC «изнутри» пользовательской сессии.

## Данные: Spark и StarRocks над одним Iceberg

Все движки работают с единым REST-каталогом `lakehouse`. У тенанта два namespace: `<tenant>-private` и `<tenant>-public`; они указывают на одноимённые S3-бакеты в SeaweedFS.

Один нюанс, который всплывает на практике: таблицы рекомендуется создавать с **явным `LOCATION`** в бакете тенанта. Используемый `JdbcCatalog` метастора не подставляет `location` namespace'а для таблиц без `LOCATION`, поэтому без явного пути данные могут оказаться не там, где ожидается.

JupyterHub запускает однопользовательские окружения на образе с PySpark и Iceberg. Из ноутбука Spark читает и пишет Iceberg-таблицы через REST-каталог с JWT пользователя. StarRocks `shared-data` использует тот же каталог через сервисного клиента Keycloak и технические S3-креды, которые создаёт `tenant-onboarding-manager`. В результате один и тот же набор таблиц доступен и из Python/Spark, и из SQL, а права проверяются в одной точке — на входе в каталог.

В репозитории есть примеры ноутбуков: `spark-starrocks-iceberg.ipynb` (совместная работа Spark и StarRocks), `iceberg-tenant-rbac.ipynb` и `iceberg-spark-tenant-rbac.ipynb` (проверка матрицы доступа), а также `starrocks-crud.ipynb`.

## Развёртывание: краткий обзор

Полная пошаговая инструкция вынесена в `QUICKSTART.md`; здесь — общая последовательность.

**Предпосылки:** Kubernetes-кластер с `kubectl`, установленные ArgoCD в namespace `argocd` и ingress-nginx, а также `docker`, `curl`, `jq`, `openssl`. Образы публичные, `imagePullSecret` не требуется, если нет приватного зеркала.

**Шаг 1. Оверлей инстанса.** Берётся готовый `live/cluster1/.../values.local.yaml`, для своего стенда меняется `common.domain` (удобно использовать `<IP>.nip.io`). Секреты dev-стенда в оверлее уже заданы — для реального контура их нужно заменить.

**Шаг 2. Root-приложение `core`.** Создаётся через ArgoCD CLI (в инструкции он запускается в Docker, чтобы не ставить бинарник на хост):

```bash
argocd app create core-umbrella \
  --repo "$REPO_URL" \
  --path deploy/core \
  --revision "$REVISION" \
  --project default \
  --dest-server https://kubernetes.default.svc \
  --dest-namespace argocd \
  --sync-policy automated --auto-prune --self-heal \
  --set-finalizer \
  --helm-set common.userOnboardingManager.users.repoURL="$REPO_URL" \
  --helm-set common.userOnboardingManager.users.revision="$REVISION" \
  --values-literal-file "/work/live/cluster1/core/values.local.yaml"
```

ArgoCD создаёт namespace `core`, `AppProject`, дочерние приложения (`core-seaweedfs`, `core-openldap`, `core-keycloak-postgresql`, `core-keycloak`, `core-iceberg-metastore`, `core-apisix`, `core-users` и др.) и OPA-манифесты. Статусы удобно наблюдать в ArgoCD UI.

**Шаг 3. Root-приложение `tenant`.** Аналогично создаётся приложение для `deploy/tenant` с оверлеем тенанта. После его развёртывания `tenant-onboarding-manager` обрабатывает namespace тенанта, а `user-onboarding-manager` доводит `PlatformUser` до `Ready=True`.

Проверка сводится к нескольким командам: поды и ingress в `core`, `PlatformUser` в namespace `<core>-users`, затем вход в JupyterHub через Keycloak и запуск ноутбука из примеров.

## Ограничения dev-стенда и что важно знать

Проект честно обозначает границы текущего состояния — это важно, если вы захотите повторить схему у себя:

- **Стенд работает без TLS.** `clientSecret`, пароли и токены передаются по HTTP.
- **Секреты dev-стенда лежат в git.** В `live/cluster1` они закоммичены для удобства воспроизведения. Для реального контура нужны Sealed Secrets / External Secrets / приватный репозиторий или передача секретов через параметры деплоя.
- **LDAP-федерация Keycloak read-only.** Изменения пользователей и групп подхватываются через кэш — до ~60 секунд. Это стоит учитывать при проверке свежевыданных прав.
- **Offboarding тенанта автоматически не выполняется.** LDAP-группы, S3-бакеты, IAM-объекты и Iceberg namespaces удаляются вручную после архивации данных. Для пользователей предусмотрен `deletionPolicy: Disable | Delete`.
- **В tenant отключены NetworkPolicy.** Для production их нужно настроить.
- **Iceberg catalog использует `JdbcCatalog` метастор** и требует явного `LOCATION` при создании таблиц.

## Выводы

Проект показывает, что lakehouse на несколько команд можно собрать из открытых компонентов и сравнительно небольшого количества клея:

- **Keycloak + LDAP** дают единый вход и единый источник групп.
- **OPA перед Iceberg REST** позволяет описать tenant-scoped RBAC декларативно, без хардкода тенантов и без правок в каждом движке.
- **Два контроллера онбординга** превращают добавление тенанта и пользователя в изменение манифестов в git.
- **ArgoCD и umbrella-чарты** делают развёртывание воспроизводимым и позволяют держать несколько инстансов в одном кластере.
- **Единый REST-каталог Iceberg** обеспечивает совместную работу Spark и StarRocks над одними и теми же таблицами.

Репозиторий с чартами, контроллерами, примерами ноутбуков и подробной документацией: [github.com/kmor76/platform](https://github.com/kmor76/platform). Для быстрого старта смотрите `QUICKSTART.md`, для деталей по RBAC — `docs/iceberg-rbac.md`, для устройства чартов — `deploy/README.md` и `live/README.md`.

*Схема RBAC-модели Iceberg (из `docs/iceberg-rbac.svg`):*

![RBAC-модель Iceberg](iceberg-rbac.png)
