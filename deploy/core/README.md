# platform-core

Umbrella-чарт (app-of-apps) для **ArgoCD**: разворачивает **Apache Iceberg
REST metastore** (из OCI-чарта GitFlic) вместе с **SeaweedFS**
(S3-совместимый warehouse), **OpenLDAP** (каталог LDAP с веб-панелью
phpLDAPadmin) и **Keycloak** (SSO) с отдельной **PostgreSQL** для него.

Values каждого дочернего чарта лежат в **отдельном файле** и повторяют
структуру default `values.yaml` этого чарта. В общем `values.yaml` остались
только значения, влияющие на работу приложения (`common.*`) и оверлеи.
Всё, что управляет развёртыванием (источник, версия, releaseName,
`syncPolicy`), задано в манифестах `templates/*-app.yaml`.

| Приложение | Источник | Версия | Values | Где задан источник |
|---|---|---|---|---|
| `iceberg-metastore` | `oci://registry.gitflic.ru/helm/project/kmor76/iceberg-metastore-ci/iceberg-metastore` (chart `iceberg-metastore`) | `0.1.1` | `values/iceberg-metastore.yaml` | `templates/iceberg-metastore-app.yaml` |
| `seaweedfs` | `https://seaweedfs.github.io/seaweedfs/helm` (chart `seaweedfs`) | `4.53.0` | `values/seaweedfs.yaml` | `templates/seaweedfs-app.yaml` |
| `openldap` | `https://jp-gouin.github.io/helm-openldap` (chart `openldap-stack-ha`) | `4.3.3` | `values/openldap.yaml` | `templates/openldap-app.yaml` |
| `keycloak-postgresql` | `https://groundhog2k.github.io/helm-charts` (chart `postgres`) | `1.6.10` | `values/keycloak-postgresql.yaml` | `templates/keycloak-postgresql-app.yaml` |
| `keycloak` | `https://codecentric.github.io/helm-charts` (chart `keycloakx`) | `7.4.0` | `values/keycloak.yaml` | `templates/keycloak-app.yaml` |

Что рендерит чарт:

- `Namespace` (по умолчанию `core`);
- `AppProject` (разрешённые источники и destination; `sourceRepos: "*"`);
- пять `Application` с автоматическим синком (`prune`, `selfHeal`):
  `seaweedfs`, `openldap` и `keycloak-postgresql` — sync-wave 1,
  `keycloak` и `iceberg-metastore` — sync-wave 2.

Внутри `openldap` (chart `openldap-stack-ha`) дополнительно поднимаются:

- `StatefulSet` `openldap` — сам каталог;
- `Deployment` `openldap-phpldapadmin` + `Service` `openldap-phpldapadmin:80`
  — веб-панель phpLDAPadmin (`phpldapadmin.enabled: true` в
  `values/openldap.yaml`). Наружу не публикуется: доступ через port-forward.
  Подчарт жёстко задаёт адрес сервера как `<release>.<namespace>`
  (`openldap.core`) и StartTLS (`tls: true`, порт 389), поэтому панель
  обязана жить в том же namespace, что и каталог.

## Структура values

```
deploy/core/
├── values.yaml                    # только работа приложения: common.* + оверлеи
├── values/
│   ├── iceberg-metastore.yaml     # values чарта iceberg-metastore (полная копия дефолтов)
│   ├── seaweedfs.yaml             # values чарта seaweedfs (полная копия дефолтов)
│   ├── openldap.yaml              # values чарта openldap-stack-ha (полная копия дефолтов)
│   ├── keycloak-postgresql.yaml   # values чарта postgres (БД Keycloak)
│   └── keycloak.yaml              # values чарта keycloakx
├── values.example.yaml            # пример оверлея с реальными значениями
├── values.local.yaml              # локальный оверлей (НЕ в git)
└── templates/
    ├── _helpers.tpl               # рендер values/<chart>.yaml + оверлей
    ├── namespace.yaml
    ├── project.yaml               # sourceRepos: "*"
    ├── seaweedfs-app.yaml         # repoURL/chart/targetRevision/releaseName/syncPolicy
    ├── openldap-app.yaml
    ├── keycloak-postgresql-app.yaml
    ├── keycloak-app.yaml
    └── iceberg-metastore-app.yaml
```

Файлы в `values/` — **templated values**: они прогоняются через `tpl` в
контексте umbrella-чарта, поэтому общие значения подставляются ссылками вида
`{{ .Values.common.s3.endpoint }}`. Структура файла при этом 1:1 совпадает с
`values.yaml` дочернего чарта: параметр задаётся на своём «родном» пути
(`catalog.s3.*`, `master.data.*`, `s3.createBuckets` и т. д.), а не через
самодельный маппинг в хелперах.

Правки, сделанные относительно upstream, помечены в файлах комментарием
`LOCAL:`.

### Общие переменные (`common.*`)

Единственный источник для того, что действительно общее:

- **S3** (`accessKey`, `secretKey`, `bucket`, `region`, `endpoint`) —
  используются SeaweedFS (`s3.credentials.admin`, `s3.createBuckets`) и
  Iceberg (`catalog.s3.*`, `catalog.warehouse = s3://<bucket>/warehouse`);
- **imagePullSecret** — `iceberg-metastore` (`imagePullSecrets`) и
  `seaweedfs` (`global.imagePullSecrets`); остальные чарты тянут публичные
  образы;
- **StorageClass** — во все PVC дочерних чартов;
- **openldap** (`domain`, `adminPassword`, `configPassword`, `storageSize`) —
  чарт `openldap-stack-ha` (включая встроенную веб-панель phpLDAPadmin);
- **keycloak** (`adminUser`, `adminPassword`, `database`, `dbUser`,
  `dbPassword`, `storageSize`) — чарты `keycloakx` и `postgres` для Keycloak;
- **namespace**, **project**.

Всё остальное (образ и тег iceberg, PVC-размеры SeaweedFS, PostgreSQL) —
в файлах соответствующих дочерних чартов, потому что это не общие значения.

### Оверлеи и секреты

Секреты в git не хранятся: в файлах `values/*.yaml` стоят плейсхолдеры
`CHANGE_ME`, реальные значения задаются в `values.local.yaml` через оверлеи
`icebergMetastore.values`, `seaweedfs.values`, `openldap.values`,
`keycloakPostgresql.values` и `keycloak.values` (структура — как у дочернего
чарта). Оверлей накладывается поверх отрендеренного файла через
`mergeOverwrite`.

> Списки (`volume.dataDirs`, `ingress.hosts`, ...) `mergeOverwrite` заменяет
> целиком, а не поэлементно.

## Предпосылки

1. **ArgoCD** установлен в кластере.
2. В ArgoCD зарегистрирован **OCI-репозиторий** GitFlic (type `helm`,
   OCI `true`) **в виде repository-Secret** — url должен быть буквально равен
   `repoURL` приложения, включая схему `oci://` и полный путь чарта:
   ```
   oci://registry.gitflic.ru/helm/project/kmor76/iceberg-metastore-ci/iceberg-metastore
   ```
   Точная команда — в `DEPLOYMENT.md`, раздел «Шаг 1.1» (`argocd repo add
   --enable-oci` не подходит: CLI-URL без схемы не матчится, sync падает с 401).
3. В ArgoCD зарегистрированы публичные helm-репозитории:
   `https://seaweedfs.github.io/seaweedfs/helm`,
   `https://jp-gouin.github.io/helm-openldap`,
   `https://codecentric.github.io/helm-charts`,
   `https://groundhog2k.github.io/helm-charts`.
4. В namespace (`core`) создан Secret `regcred` для pull приватного
   образа `iceberg-rest`:
   ```bash
   kubectl create ns core
   kubectl -n core create secret docker-registry regcred \
     --docker-server=registry.gitflic.ru \
     --docker-username=<логин> \
     --docker-password=<транспортный токен>
   ```
   Имя секрета настраивается: `common.imagePullSecret`.

## Установка

```bash
# 1. Оверлей с реальными значениями (НЕ коммитить)
cp deploy/core/values.example.yaml deploy/core/values.local.yaml
$EDITOR deploy/core/values.local.yaml   # s3 ключи, pg-пароль

# 2. Проверка
helm lint deploy/core
helm template deploy/core -f deploy/core/values.local.yaml

# 3. Применить (создаст Namespace, AppProject, 5 Application)
helm template deploy/core -f deploy/core/values.local.yaml | kubectl apply -f -
```

Либо использовать как root-приложение ArgoCD: `repoURL` = git-репозиторий,
`path` = `deploy/core`, `type` = `helm`, и то же значение `values`.

> **Финализатор root-приложения.** При создании через CLI добавьте
> `--set-finalizer`: тогда у `core-umbrella` появится
> `resources-finalizer.argocd.argoproj.io` и удаление root-приложения
> каскадно снесёт Namespace, AppProject, дочерние Application и их ресурсы.
> Без этого флага (и без `metadata.finalizers` в манифесте, если создаёте
> `kubectl apply`) `kubectl delete app core-umbrella` удалит только сам
> объект Application. Подробности и порядок ручной очистки —
> `DEPLOYMENT.md`, раздел «Удаление приложений `core`».

> **Миграция 0.1.0 → 0.2.0.** `common.postgres.*`,
> `common.seaweedfsStorage.*` и `icebergMetastore.image.*` удалены. Пароль
> PostgreSQL теперь задаётся как `icebergMetastore.values.catalog.jdbc.password`,
> размеры PVC SeaweedFS — в `values/seaweedfs.yaml`, образ — в
> `values/iceberg-metastore.yaml`. Старые ключи в `values.local.yaml`
> игнорируются, их нужно перенести.
>
> **Миграция 0.2.0 → 0.3.0.** Ключи `icebergMetastore.{repoURL,chart,
> targetRevision,releaseName}`, `seaweedfs.{...}` и блок `syncPolicy` удалены
> из `values.yaml` — они перенесены в `templates/*-app.yaml`. Если вы
> переопределяли версию чарта или syncPolicy через `values.local.yaml`,
> правьте теперь манифесты соответствующих `Application`.

ArgoCD сам синкает приложения; порядок обеспечивается sync-wave.

## Обновление версии дочернего чарта

1. Изменить `targetRevision` в манифесте приложения:
   `templates/seaweedfs-app.yaml` или `templates/iceberg-metastore-app.yaml`.
2. Обновить `values/<chart>.yaml` под новый `values.yaml` чарта. Сверка:

   ```bash
   deploy/core/scripts/sync-child-values.sh seaweedfs 4.54.0
   deploy/core/scripts/sync-child-values.sh iceberg-metastore 0.2.0
   deploy/core/scripts/sync-child-values.sh openldap 4.3.3
   deploy/core/scripts/sync-child-values.sh keycloak 7.4.0
   deploy/core/scripts/sync-child-values.sh keycloak-postgresql 1.6.10
   ```

   Скрипт ничего не перезаписывает: он скачивает upstream-чарт и печатает
   diff «upstream defaults vs наш файл». Перенесите изменения вручную,
   сохранив строки, помеченные `LOCAL:`.

## Проверка после синка

```bash
kubectl -n core get pods
kubectl -n core get svc iceberg-metastore seaweedfs-s3

# REST API метастора
kubectl -n core port-forward svc/iceberg-metastore 8181:8181 &
curl http://localhost:8181/v1/config

# Каталог LDAP (bind администратором; пароль — common.openldap.adminPassword)
kubectl -n core port-forward svc/openldap 389:389 &
ldapsearch -x -H ldap://localhost:389 -D "cn=admin,dc=<domain>,dc=<tld>" -w '<пароль>' -b "dc=<domain>,dc=<tld>"

# Веб-панель каталога (phpLDAPadmin, сервис openldap-phpldapadmin:80)
kubectl -n core port-forward svc/openldap-phpldapadmin 8080:80 &
# затем http://localhost:8080/ — вход: DN "cn=admin,dc=<domain>,dc=<tld>"
# и пароль common.openldap.adminPassword

# Keycloak (сервис keycloak-http, внутри — порт 80)
kubectl -n core port-forward svc/keycloak-http 8080:80 &
curl -s http://localhost:8080/realms/master/.well-known/openid-configuration
```

`<domain>`/`<tld>` — из `common.openldap.domain` (например `platform.local` →
`dc=platform,dc=local`).

Данные таблиц пишутся в `s3://lakehouse/warehouse` (бакет создаёт
post-install hook SeaweedFS).
