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

Внутри `keycloak` (chart `keycloakx`) дополнительно создаётся:

- `Secret` `keycloak-realm-import` с файлом `platform-realm.json` — описание
  realm `platform`, в котором включена **LDAP-пользовательская федерация** на
  OpenLDAP. Secret монтируется в `/opt/keycloak/data/import`, Keycloak
  стартует с `--import-realm` и импортирует конфигурацию при первом запуске.
  Пользователи в Keycloak **не копируются** (`importEnabled: false`,
  `editMode: READ_ONLY`): они читаются из каталога, а пароли проверяются
  bind'ом в LDAP.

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
├── files/
│   ├── openldap/
│   │   └── directory.ldif         # демо-каталог: 4 группы + 4 пользователя (tpl, шаблон)
│   └── keycloak/
│       └── platform-realm.json    # realm platform + LDAP-федерация (tpl, шаблон)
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
- **openldap** (`domain`, `serviceName`, `adminPassword`, `configPassword`,
  `storageSize`) — чарт `openldap-stack-ha` (включая встроенную веб-панель
  phpLDAPadmin). `serviceName` — адрес каталога для LDAP-провайдера Keycloak;
- **keycloak** (`realm`, `adminUser`, `adminPassword`, `database`, `dbUser`,
  `dbPassword`, `storageSize`) — чарты `keycloakx` и `postgres` для Keycloak.
  `realm` — realm с LDAP-федерацией (имя файла импорта тоже собирается из него);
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

# LDAP-федерация: пользователь каталога должен получить токен Keycloak.
# Демо-учётки из files/openldap/directory.ldif (пароль = логин).
curl -s -X POST http://localhost:8080/realms/platform/protocol/openid-connect/token \
  -d client_id=admin-cli -d grant_type=password \
  -d username=tenant-member -d password=tenant-member | head -c 120
```

`<domain>`/`<tld>` — из `common.openldap.domain` (например `platform.local` →
`dc=platform,dc=local`).

### LDAP-федерация в Keycloak

Realm `platform` (имя — `common.keycloak.realm`) создаётся при первом старте
Keycloak из `files/keycloak/platform-realm.json`. В нём объявлен
LDAP-провайдер `openldap`:

- адрес — `ldap://<common.openldap.serviceName>:389`;
- bind — `cn=admin,dc=...` с паролем `common.openldap.adminPassword`;
- пользователи — `ou=users,dc=...` (атрибут логина `uid`, UUID `entryUUID`);
- группы — `groupOfNames` в `ou=groups,dc=...` (по одному `member`);
- `importEnabled: false`, `editMode: READ_ONLY` — **пользователи не
  импортируются в БД Keycloak**, они читаются из каталога на лету, пароли
  проверяются bind'ом в LDAP.

Каталог при первом старте создаётся из `files/openldap/directory.ldif`
(`customLdifFiles` в `values/openldap.yaml`) — дефолтное дерево Bitnami
(`user01`/`user02`/`readers`) не создаётся. Демо-учётки (пароль = логин):

| Пользователь / группа | email |
|---|---|
| `tenant-member` | `tenant-member@<domain>` |
| `tenant-consumer` | `tenant-consumer@<domain>` |
| `tenant2-member` | `tenant2-member@<domain>` |
| `tenant2-consumer` | `tenant2-consumer@<domain>` |

Каждый пользователь состоит ровно в одноимённой группе. Учётные записи
демонстрационные: пароль совпадает с логином, `mail` — `<uid>@<domain>`.

### Группы LDAP в токене (`groups`)

В realm объявлен client scope `groups` с маппером
`oidc-group-membership-mapper`, и он входит в `defaultDefaultClientScopes`.
Поэтому группы из каталога попадают в оба токена любого клиента realm
без явного запроса scope:

| claim | значение |
|---|---|
| `groups` | `["tenant-member"]` (имя без слеша, `full.path=false`) |
| `email` | `tenant-member@<domain>` |
| `name` | `Tenant Member` |
| `preferred_username` | `tenant-member` |
| `given_name` / `family_name` | `Tenant` / `Member` |
| `sub` | `f:<provider-id>:tenant-member` |

Проверка (нужен клиент с `direct access grants`):

```bash
curl -s -X POST http://localhost:8080/realms/platform/protocol/openid-connect/token \
  -d client_id=<client> -d grant_type=password \
  -d username=tenant-member -d password=tenant-member \
  -d scope="openid email profile groups" \
  | jq -r '.access_token' | cut -d. -f2 | tr '_-' '/+' \
  | base64 -d 2>/dev/null | jq '.groups'
# ["tenant-member"]
```

Ограничения:

- **`clientScopes` в realm JSON отключает создание встроенных scopes.**
  Если объявить в JSON хотя бы один scope, Keycloak не создаст `profile`,
  `email`, `roles` и остальные автоматически — их нужно описать явно
  (они перечислены в `platform-realm.json`). Без этого из токена пропадут
  `email`, `name`, `preferred_username` и `realm_access`.
- **Формат групп** задаётся `full.path`: `false` → `tenant-member`,
  `true` → `/tenant-member`. Сейчас используется `false`.

### Актуальность данных LDAP

Синхронизации «по расписанию» между LDAP и Keycloak здесь нет: периодический
full/changed sync в Keycloak включается только вместе с `importEnabled=true`,
а у нас федерация read-only. Вместо неё работает кэш пользователей:

- `cachePolicy: MAX_LIFESPAN`, `maxLifespan: 60000` — запись кэша живёт
  60 секунд, поэтому изменения пользователей и групп в каталоге видны в
  токене не позже чем через минуту;
- пока пользователь не закэширован (первый вход), данные читаются из LDAP
  сразу;
- `fullSyncPeriod` / `changedSyncPeriod` оставлены `-1` — при
  `importEnabled=false` они не используются.

Ускорить отклик можно через `cachePolicy: NO_CACHE` (каждый запрос идёт в
LDAP) или принудительно сбросить кэш:

```bash
curl -s -X POST -H "Authorization: Bearer $TOKEN" \
  http://localhost:8080/admin/realms/platform/clear-user-cache
```

Проверка:

```bash
# список федеративных пользователей (id вида f:<provider-id>:<username>)
TOKEN=$(curl -s -X POST http://localhost:8080/realms/master/protocol/openid-connect/token \
  -d client_id=admin-cli -d grant_type=password -d username=admin \
  -d 'password=<common.keycloak.adminPassword>' | jq -r .access_token)
curl -s -H "Authorization: Bearer $TOKEN" \
  http://localhost:8080/admin/realms/platform/users | jq '.[].username'
```

Ограничения:

- **Импорт realm одноразовый**: `--import-realm` пропускает уже существующий
  realm, поэтому правки `platform-realm.json` не применятся к живому realm.
  Чтобы применить — удалить realm `platform` и пересинкать приложение
  (либо перейти на `keycloak-config-cli`, который обновляет realm
  идемпотентно).
- **Пользователи заводятся только в каталоге** (phpLDAPadmin или `ldapadd`);
  перезапуск Keycloak не нужен.
- **LDIF применяется только к пустому PVC**: `customLdifFiles` выполняется
  один раз при инициализации базы. Чтобы применить правки
  `files/openldap/directory.ldif` (или новый набор учёток), нужно удалить
  PVC `data-openldap-0` / пересоздать приложение.
- **Демо-пароли**: у всех учёток пароль равен логину. Для чего-то, кроме
  демонстрации, задайте пароли в LDIF либо замените `userPassword` через
  phpLDAPadmin.
- **Мапперы объявлены явно**: при импорте realm Keycloak не создаёт
  дефолтные LDAP-мапперы, без них федерация падает с
  `User returned from LDAP has null username`.
- **`givenName`/`sn`/`mail`** маппятся в `firstName`/`lastName`/`email`.
  Если в каталоге нет `mail`, email в Keycloak будет пустым.

Данные таблиц пишутся в `s3://lakehouse/warehouse` (бакет создаёт
post-install hook SeaweedFS).
