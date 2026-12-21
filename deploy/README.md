# deploy — развёртывание через ArgoCD

В этой папке лежат **umbrella-чарты (app-of-apps)** `core/` и `tenant/`, с
помощью которых ArgoCD разворачивает в Kubernetes:

- **Apache Iceberg REST metastore** — из публичного Helm-чарта в OCI-реестре
  GHCR (`oci://ghcr.io/kmor76/charts/iceberg-metastore`);
- **SeaweedFS** — S3-совместимый warehouse из публичного Helm-репозитория
  (`https://seaweedfs.github.io/seaweedfs/helm`);
- **OpenLDAP** — каталог LDAP (`https://jp-gouin.github.io/helm-openldap`);
- **Keycloak** — Identity Provider / SSO (`https://codecentric.github.io/helm-charts`)
  с отдельной **PostgreSQL** (`https://groundhog2k.github.io/helm-charts`);
- **Apache APISIX** — gateway перед Iceberg REST metastore
  (`https://apache.github.io/apisix-helm-chart`) с **OPA**-авторизацией
  (raw Deployment/Service/ConfigMap и политика `files/opa/iceberg.rego`).
  OPA проверяет JWT Keycloak и tenant-scoped RBAC: `<tenant>-admin`/
  `<tenant>-member` — read/write в `<tenant>-private`/`<tenant>-public`,
  `<tenant>-consumer` — read-only в `<tenant>-public`, `platform-admin` —
  жизненный цикл namespace;
- **JupyterHub** — интерактивные ноутбуки (`tenant/`, публичный helm-чарт
  `https://hub.jupyter.org/helm-chart`), вход напрямую через Keycloak;
- **oauth2-proxy** — OIDC-gateway тенанта (`tenant/`, forward-auth для
  ingress-nginx): закрывает демо-сервис и будущие tenant-приложения;
- **StarRocks** (opt-in) — SQL-движок тенанта (`tenant/`, чарт `starrocks`):
  `shared-nothing` (FE+BE) или `shared-data` (FE+CN + S3 SeaweedFS);
  cluster-wide оператор и CRD `StarRocksCluster` ставятся один раз в `core`
  (чарт `operator`, `common.starrocksOperator.enabled`).

Ниже описано: как устроен umbrella-чарт, как менять значения и как добавить
в него ещё один Helm-чарт.

---

## 1. Механизм работы umbrella-чарта

### Идея app-of-apps

Umbrella-чарт — это Helm-чарт, который **не разворачивает сами приложения**,
а генерирует **ArgoCD Application** для каждого чарта. ArgoCD видит эти
Application как свои объекты и уже сам синкает (скачивает и применяет)
целевые Helm-чарты.

```
deploy/core/ (Helm chart)
  │  helm template -> YAML
  ▼
Namespace (core) ───── AppProject (core)
      │                        │  разрешает источники и namespace
      ▼                        ▼
┌──────────────────────────┐   ┌──────────────────────────┐
│ Application seaweedfs   │   │ Application iceberg-metastore │
│ source:                 │   │ source:                  │
│   repoURL: helm-repo    │   │   repoURL: oci://.../iceberg-metastore │
│   chart: seaweedfs      │   │   chart: iceberg-metastore │
│   targetRevision: 4.53.0│   │   targetRevision: 0.1.0    │
│   helm.values: values/*  │ │   helm.values: values/*    │
└──────────────────────────┘   └──────────────────────────┘
        │                                │
        ▼ sync-wave 1                   ▼ sync-wave 2
   SeaweedFS (master/volume/filer/s3)   Iceberg REST + PostgreSQL
                                         ▲
                                         │ sync-wave 3
                         ingress-nginx ─► APISIX ─► OPA
```

### Что именно рендерит чарт (`core/templates/`)

| Файл | Что создаёт |
|---|---|
| `namespace.yaml` | Namespace = `common.name` |
| `project.yaml` | `AppProject` = `common.name` — `sourceRepos: "*"` и destination (`namespace`) |
| `seaweedfs-app.yaml` | `Application <name>-seaweedfs`, sync-wave `1`; источник, версия, releaseName, `syncPolicy` |
| `openldap-app.yaml` | `Application <name>-openldap`, sync-wave `1`; источник, версия, releaseName, `syncPolicy` |
| `keycloak-postgresql-app.yaml` | `Application <name>-keycloak-postgresql`, sync-wave `1`; источник, версия, releaseName, `syncPolicy` |
| `keycloak-app.yaml` | `Application <name>-keycloak`, sync-wave `2`; источник, версия, releaseName, `syncPolicy` |
| `iceberg-metastore-app.yaml` | `Application <name>-iceberg-metastore`, sync-wave `2`; источник, версия, releaseName, `syncPolicy` |
| `apisix-app.yaml` | `Application <name>-apisix`, sync-wave `3`; gateway перед метастором |
| `starrocks-operator-app.yaml` | `Application <name>-starrocks-operator`, sync-wave `0`; cluster-wide оператор StarRocks (opt-in) |
| `opa/opa.yaml` | raw `Deployment`/`Service`/`ConfigMap` `<name>-opa`, sync-wave `2` |

### Несколько экземпляров

`common.name` — единственное значение, которое делает экземпляр
самодостаточным: оно задаёт namespace, имя AppProject, префикс имён
Application/release'ов и ClusterIP-DNS (`<name>-keycloak-http.<name>.svc...`),
а вместе с `common.domain` — публичные хосты `<name>-<service>.<domain>`.
Поэтому чарт можно развернуть в кластере несколько раз одновременно, в том
числе из **разных веток git**: на каждую ветку создаётся свой
root-Application (`core-umbrella` → `master`, `core2-umbrella` → `feat/...`),
и каждая ветка тянет чарт из себя.

```
root app core-umbrella  (revision master)   -> common.name=core  -> ns core
root app core2-umbrella (revision feat/x)   -> common.name=core2 -> ns core2
```

`deploy/tenant` устроен так же: `common.name` задаёт namespace, AppProject,
префикс Application/release/ресурсов (`<name>-jupyterhub`,
`<name>-oauth2-proxy`, `<name>-spark`) и публичные хосты
`<name>-jupyter.<common.domain>` / `<name>-demo.<common.domain>`. Второй tenant —
второй root-Application (`tenant2-umbrella`) со своим `live/cluster2/tenant2/values.local.yaml`
и, при необходимости, `--revision` другой ветки. Имена `common.name` должны
быть уникальны в кластере.

Значения конкретных инстансов лежат в `live/<cluster>/<name>/values.local.yaml`
(папка = `common.name`, см. `live/README.md`). Файлы коммитятся в git вместе
с секретами dev-стенда.

### Общие переменные и отдельные values дочерних чартов

Values каждого дочернего чарта лежат в **отдельном файле**, структура
которого 1:1 повторяет default `values.yaml` этого чарта:

| Файл | Что содержит |
|---|---|
| `core/values/iceberg-metastore.yaml` | values чарта `iceberg-metastore` |
| `core/values/seaweedfs.yaml` | values чарта `seaweedfs` |
| `core/values/openldap.yaml` | values чарта `openldap-stack-ha` |
| `core/values/keycloak-postgresql.yaml` | values чарта `postgres` (БД Keycloak) |
| `core/values/keycloak.yaml` | values чарта `keycloakx` |
| `core/values/apisix.yaml` | values чарта `apisix` (standalone-маршрут + OPA-плагин) |
| `core/values/starrocks-operator.yaml` | values чарта `operator` StarRocks (cluster-wide оператор, opt-in) |
| `core/values.yaml` | только работа приложения: `common.*` + оверлеи `*.values` |
| `tenant/values/jupyterhub.yaml` | values чарта `jupyterhub` (вход через Keycloak) |
| `tenant/values/oauth2-proxy.yaml` | values чарта `oauth2-proxy` (forward-auth тенанта) |
| `tenant/values/starrocks.yaml` | values чарта `starrocks` (FE+BE или FE+CN) |
| `tenant/scripts/keycloak-ensure-tenant-client.sh` | ручной fallback для OIDC-клиента тенанта (обычно его создаёт tenant-onboarding-manager) |
| `core/files/opa/iceberg.rego` | политика OPA для Iceberg REST API (JWT Keycloak + группы) |
| `core/files/s3-policies/*.json` | шаблоны IAM policy для tenant-onboarding-manager |
| `core/scripts/keycloak-ensure-iceberg-client.sh` | создать/обновить клиента `iceberg` в существующем realm |
| `core/templates/tenant-onboarding-manager.yaml` | CronJob/SA/ClusterRole/Secret/ConfigMap онбординга tenant'ов |
| `core/templates/platform-user-crd.yaml` | CRD `PlatformUser` для GitOps-онбординга пользователей |
| `core/templates/user-onboarding-manager.yaml` | Deployment/RBAC/Secret контроллера пользователей |
| `core/templates/users-app.yaml` | Application `<name>-users` (источник — `live/<cluster>/<name>/users`) |
| `users/` | инструкция и пример `PlatformUser`; манифесты инстанса — `live/<cluster>/<name>/users/` (см. `users/README.md`) |
| `core/templates/<chart>-app.yaml` | управление развёртыванием: `repoURL`, `chart`, `targetRevision`, `releaseName`, `syncPolicy` |

Общее — то, что реально используется несколькими чартами — определено один
раз в `common.*`:

```yaml
common:
  name: core            # namespace + имя AppProject + префикс Application/release/хостов
  domain: <IP>.nip.io   # публичные хосты: <name>-<service>.<domain>
  imagePullSecret: regcred
  storageClass: ""
  s3:
    accessKey: ...        # используется И SeaweedFS, И Iceberg
    secretKey: ...
    bucket: lakehouse     # SeaweedFS: s3.createBuckets; Iceberg: s3://<bucket>/warehouse
    region: us-east-1
    endpoint: ""        # пусто -> http://<name>-seaweedfs-s3:8333

  openldap:
    domain: platform.local  # LDAP_ROOT = dc=...,dc=...
    adminPassword: ...      # секрет — оверлей live/<cluster>/<name>/values.local.yaml
    configPassword: ...
    storageSize: 2Gi
  keycloak:
    adminUser: admin
    adminPassword: ...      # секрет
    database: keycloak
    dbUser: keycloak
    dbPassword: ...         # секрет
    storageSize: 5Gi
  apisix:
    enabled: true
    path: /v1                   # Ingress-хост: <name>-iceberg.<domain>
    ingress:
      enabled: true             # публикация через ingress-nginx
```

Файлы в `values/` прогоняются через `tpl` (см.
`core/templates/_helpers.tpl`), поэтому ссылаются на общее напрямую:

```yaml
# values/iceberg-metastore.yaml
catalog:
  warehouse: "s3://{{ .Values.common.s3.bucket }}/warehouse"
  s3:
    endpoint: {{ include "core.s3Endpoint" . }}
    accessKeyId: "{{ .Values.common.s3.accessKey }}"
```

Так один источник значений (`common.*`) автоматически попадает в оба чарта,
а всё неуниверсальное лежит на «родных» путях чарта и не требует кода
маппинга в хелперах.

### Ключевые поля Application

```yaml
spec:
  project: core                    # AppProject = common.name
  source:
    repoURL: <helm-repo или OCI-путь>
    chart: <имя чарта>             # обязательно и для OCI (валидация ArgoCD)
    targetRevision: <версия>
    helm:
      releaseName: <name>-<chart>   # core.prefixed
      values: |...                  # из values/<chart>.yaml + оверлей
  destination:
    server: https://kubernetes.default.svc
    namespace: core                # = common.name
  syncPolicy:
    automated: { prune: true, selfHeal: true }
    syncOptions: [CreateNamespace=true, ServerSideApply=true]
```

**Важно про OCI (ArgoCD v3.x):** для чартов из OCI-реестра `repoURL` должен
указывать на **полный путь чарта** (например
`oci://ghcr.io/kmor76/charts/iceberg-metastore`), а поле `chart` всё равно
обязательно. Публичный GHCR не требует кредов, но репозиторий регистрируется
как OCI (`enableOCI: "true"`, без `username`/`password`); для приватного
зеркала добавьте логин/токен.

### Порядок синка

sync-wave: **1** — `seaweedfs`, `openldap`, `keycloak-postgresql`;
**2** — `keycloak`, `iceberg-metastore` и raw-манифесты OPA; **3** — `apisix`.
Сначала поднимаются S3-шлюз, каталог LDAP и БД Keycloak; затем Keycloak
(нужна БД), метастор (нужен `catalog.s3.endpoint`) и OPA; после них — APISIX,
который проксирует `/v1/*` в метастор. В tenant `jupyterhub` — wave 1,
`oauth2-proxy` — wave 2, демо-сервис — wave 3.

---

## 2. Процесс изменения values

### 2.1. Где какие значения лежат

| Значение | Где править |
|---|---|
| Namespace, storageClass, imagePullSecret | `common.*` в `deploy/core/values.yaml` |
| S3-ключи, пароли PostgreSQL/OpenLDAP/Keycloak (секреты) | **`live/cluster1/core/values.local.yaml`** |
| Версии чартов, releaseName, `syncPolicy` | `deploy/core/templates/<chart>-app.yaml` |
| Параметры iceberg-чарта (образ, ingress, PostgreSQL, catalog.*) | `deploy/core/values/iceberg-metastore.yaml` |
| Параметры seaweedfs-чарта (PVC, реплики, s3.*) | `deploy/core/values/seaweedfs.yaml` |
| Параметры openldap-чарта (реплики, persistence, каталог) | `deploy/core/values/openldap.yaml` |
| Параметры PostgreSQL Keycloak | `deploy/core/values/keycloak-postgresql.yaml` |
| Параметры keycloak-чарта (образ, БД, ingress) | `deploy/core/values/keycloak.yaml` |
| Параметры APISIX (standalone-маршрут, OPA-плагин, Ingress) | `deploy/core/values/apisix.yaml` |
| Политика OPA (JWT + группы) | `deploy/core/files/opa/iceberg.rego` |
| Параметры JWT/Keycloak для OPA | `deploy/core/values.yaml` → `common.apisix.opa.auth.*` |
| Публичный хост/включение APISIX Ingress | `common.apisix.*` в `live/cluster1/core/values.local.yaml` |
| Точечные правки/секреты чарта | оверлеи `<app>.values` в `live/cluster1/core/values.local.yaml` |

### 2.2. Стандартный цикл изменения

```bash
# из корня репозитория

# 1. Правьте нужное место:
#    deploy/core/values.yaml                     — общее для всех инстансов
#    deploy/core/values/iceberg-metastore.yaml   — iceberg-чарт
#    deploy/core/values/seaweedfs.yaml           — seaweedfs-чарт
#    deploy/core/values/openldap.yaml            — openldap-чарт
#    deploy/core/values/keycloak-postgresql.yaml — БД Keycloak
#    deploy/core/values/keycloak.yaml            — keycloak-чарт
#    deploy/core/values/apisix.yaml              — APISIX/OPA-плагин
#    deploy/core/files/opa/iceberg.rego          — политика OPA
#    deploy/core/templates/*-app.yaml            — версии/releaseName/syncPolicy
#    live/cluster1/core/values.local.yaml                 — инстанс: домен, секреты, оверлеи
$EDITOR deploy/core/values.yaml
$EDITOR deploy/core/values/iceberg-metastore.yaml
$EDITOR deploy/core/values/seaweedfs.yaml
$EDITOR live/cluster1/core/values.local.yaml

# 2. Локальная проверка (без кластера)
helm lint deploy/core
helm template deploy/core -f live/cluster1/core/values.local.yaml > /tmp/umbrella.yaml

# 3. Применение в кластер
helm template deploy/core -f live/cluster1/core/values.local.yaml | kubectl apply -f -
```

После `kubectl apply` ArgoCD сам заметит изменение `Application`/`AppProject`
и пересинкает приложения (`automated.selfHeal`). Никаких ручных
`argocd app sync` обычно не требуется.

### 2.3. Как поменять версию чарта или образ

Например, обновить iceberg-чарт до `0.2.0` — в
`core/templates/iceberg-metastore-app.yaml`:

```yaml
  source:
    repoURL: oci://ghcr.io/kmor76/charts/iceberg-metastore
    chart: iceberg-metastore
    targetRevision: 0.2.0          # <-- новая версия
```

Если в новой версии меняется образ (например `image.tag: 1.13.0`) — это
`core/values/iceberg-metastore.yaml` → `image.tag`.

Для SeaweedFS — `core/templates/seaweedfs-app.yaml`:

```yaml
    targetRevision: 4.54.0          # когда появится образ 4.54 на Docker Hub
```

После смены версии сверьте `core/values/<chart>.yaml` с upstream:

```bash
deploy/core/scripts/sync-child-values.sh seaweedfs 4.54.0
```

### 2.4. Как поменять бакет/ключи

```yaml
common:
  s3:
    bucket: my-warehouse          # новый бакет (SeaweedFS создаст его)
    accessKey: ...                # одинаковый для обоих чартов
    secretKey: ...
```

Менять **в одном месте** — SeaweedFS и Iceberg подхватят.

### 2.5. Разворачивание из свежего клона

```bash
cp deploy/core/values.example.yaml live/cluster1/core/values.local.yaml
$EDITOR live/cluster1/core/values.local.yaml   # common.name/domain, ключи S3, пароль postgres

helm template deploy/core -f live/cluster1/core/values.local.yaml | kubectl apply -f -
```

Предпосылки в кластере (ArgoCD, зарегистрированные репозитории, Secret
`regcred`) описаны в `deploy/core/README.md`.

---

## 3. Как добавить ещё один Helm-чарт в umbrella

Добавление нового чарта — например `my-service` из репозитория
`https://charts.example.com` — состоит из 6 шагов.

### Шаг 1. Добавить только оверлей в `core/values.yaml`

Источник и версия задаются в манифесте Application (шаг 4), поэтому в
`values.yaml` нужна лишь секция для оверлея значений:

```yaml
# под секцией seaweedfs:
myService:
  # Оверлей поверх values/my-service.yaml (структура — как у чарта).
  values: {}
```

### Шаг 2. Положить values чарта в `core/values/my-service.yaml`

Скопируйте default `values.yaml` нового чарта в
`core/values/my-service.yaml` (структура — как у самого чарта) и
подставьте общие значения ссылками на `common.*`:

```yaml
# values/my-service.yaml — копия values.yaml чарта my-service 1.2.3
# Префикс экземпляра — хелпером: <name>-my-service.
fullnameOverride: "{{ include "core.prefixed" (list . "my-service") }}"
s3:
  endpoint: {{ include "core.s3Endpoint" . }}
  accessKeyId: "{{ .Values.common.s3.accessKey }}"
  secretAccessKey: "{{ .Values.common.s3.secretKey }}"
imagePullSecrets:
  - name: {{ .Values.common.imagePullSecret }}
```

Файл прогоняется через `tpl`, поэтому ссылки на `common.*` работают. Всё, что
специфично для чарта, остаётся на его «родных» путях.

> Секреты в файл не пишите: для них есть оверлей `myService.values` в
> `live/<cluster>/<name>/values.local.yaml`.

### Шаг 3. Добавить хелпер в `_helpers.tpl`

Один вызов универсального сборщика — и values чарта готовы:

```yaml
{{- define "argocd.my-service.values" -}}
{{- include "argocd.childValues" (dict "file" "values/my-service.yaml" "app" "myService" "ctx" .) -}}
{{- end }}
```

### Шаг 4. Создать `core/templates/my-service-app.yaml`

Скопируйте по образцу `seaweedfs-app.yaml`. Источник, версия и `syncPolicy`
задаются здесь литералами, а имя Application/releaseName и namespace — через
хелперы `core.prefixed` / `core.name`:

```yaml
apiVersion: argoproj.io/v1alpha1
kind: Application
metadata:
  name: {{ include "core.prefixed" (list . "my-service") }}
  namespace: {{ include "argocd.controlNamespace" . }}
  annotations:
    argocd.argoproj.io/sync-wave: "3"   # после seaweedfs и iceberg
  finalizers:
    # Именно с доменом .argocd — иначе контроллер не обработает финализатор
    # и Application застрянет в Terminating.
    - resources-finalizer.argocd.argoproj.io
spec:
  project: {{ include "core.name" . }}
  source:
    repoURL: https://charts.example.com
    chart: my-service
    targetRevision: 1.2.3
    helm:
      releaseName: {{ include "core.prefixed" (list . "my-service") }}
      values: |-
{{ include "argocd.my-service.values" . | indent 8 }}
  destination:
    server: https://kubernetes.default.svc
    namespace: {{ include "core.name" . }}
  syncPolicy:
    automated:
      prune: true
      selfHeal: true
    syncOptions:
      - CreateNamespace=true
      - ServerSideApply=true
    retry:
      limit: 10
      backoff:
        duration: 30s
        factor: 2
        maxDuration: 10m
```

### Шаг 5. Проверить/дополнить `AppProject`

- **Источники**: `project.yaml` → `spec.sourceRepos` уже равен `"*"`,
  отдельно добавлять репозиторий не нужно. Ограничение доступа остаётся на
  уровне repository-Secret'ов ArgoCD.
- **Cluster-ресурсы**: если чарт создаёт ClusterRole/ClusterRoleBinding и т.п.,
  добавьте их в `spec.clusterResourceWhitelist` (как сделано для seaweedfs).
- Если чарт деплоится в другой namespace — добавьте destination в проект и
  поправьте `destination.namespace` в шаблоне.

### Шаг 6. Проверка и применение

```bash
helm lint deploy/core
helm template deploy/core -f live/cluster1/core/values.local.yaml | kubectl apply -f -
```

После этого в ArgoCD появится новое приложение, которое синканет
`my-service` автоматически.
