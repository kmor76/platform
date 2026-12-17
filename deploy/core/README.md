# platform-core

Umbrella-чарт (app-of-apps) для **ArgoCD**: разворачивает **Apache Iceberg
REST metastore** (из OCI-чарта GHCR) вместе с **SeaweedFS**
(S3-совместимый warehouse), **OpenLDAP** (каталог LDAP с веб-панелью
phpLDAPadmin), **Keycloak** (SSO) с отдельной **PostgreSQL** для него и
**Apache APISIX** с **OPA**-авторизацией перед метастором: OPA проверяет
JWT Keycloak и tenant-scoped RBAC: `<tenant>-admin`/`<tenant>-member` — read/write в `<tenant>-private`/`<tenant>-public`, `<tenant>-consumer` — read-only в `<tenant>-public`, `platform-admin` — только жизненный цикл namespace.

Values каждого дочернего чарта лежат в **отдельном файле** и повторяют
структуру default `values.yaml` этого чарта. В общем `values.yaml` остались
только значения, влияющие на работу приложения (`common.*`) и оверлеи.
Всё, что управляет развёртыванием (источник, версия, releaseName,
`syncPolicy`), задано в манифестах `templates/*-app.yaml`.

Имена ниже — для экземпляра с `common.name: core`. Для другого экземпляра
перед именем появляется его `common.name` (например `core2-seaweedfs`).

| Приложение | Источник | Версия | Values | Где задан источник |
|---|---|---|---|---|
| `iceberg-metastore` | `oci://ghcr.io/kmor76/charts/iceberg-metastore` (chart `iceberg-metastore`) | `0.1.0` | `values/iceberg-metastore.yaml` | `templates/iceberg-metastore-app.yaml` |
| `seaweedfs` | `https://seaweedfs.github.io/seaweedfs/helm` (chart `seaweedfs`) | `4.53.0` | `values/seaweedfs.yaml` | `templates/seaweedfs-app.yaml` |
| `openldap` | `https://jp-gouin.github.io/helm-openldap` (chart `openldap-stack-ha`) | `4.3.3` | `values/openldap.yaml` | `templates/openldap-app.yaml` |
| `keycloak-postgresql` | `https://groundhog2k.github.io/helm-charts` (chart `postgres`) | `1.6.10` | `values/keycloak-postgresql.yaml` | `templates/keycloak-postgresql-app.yaml` |
| `keycloak` | `https://codecentric.github.io/helm-charts` (chart `keycloakx`) | `7.4.0` | `values/keycloak.yaml` | `templates/keycloak-app.yaml` |
| `oauth2-proxy` | `https://oauth2-proxy.github.io/manifests` (chart `oauth2-proxy`) | `10.7.4` | `values/oauth2-proxy.yaml` | `templates/oauth2-proxy-app.yaml` |
| `apisix` | `https://apache.github.io/apisix-helm-chart` (chart `apisix`) | `3.1.0` | `values/apisix.yaml` | `templates/apisix-app.yaml` |

Что рендерит чарт (имена — с префиксом `common.name`):

- `Namespace` (= `common.name`);
- `AppProject` (= `common.name`; разрешённые источники и destination,
  `sourceRepos: "*"`);
- `Application` `<name>-*` с автоматическим синком (`prune`, `selfHeal`):
  базово шесть — `<name>-seaweedfs`, `<name>-openldap` и
  `<name>-keycloak-postgresql` — sync-wave 1, `<name>-keycloak` и
  `<name>-iceberg-metastore` — sync-wave 2, `<name>-apisix` — sync-wave 3; при
  `common.gateway.enabled: true` добавляется `<name>-oauth2-proxy` — sync-wave 3;
  при `common.apisix.enabled: false` Application `<name>-apisix` не создаётся;
- OPA-сервер `<name>-opa` (Deployment/Service/ConfigMap, sync-wave 2) —
  raw-манифесты в `templates/opa/opa.yaml`, политика в
  `files/opa/iceberg.rego` (только при `common.apisix.enabled: true`);
  проверяет JWT Keycloak и группы;
- демо-сервис `<name>-gateway-demo` (Deployment/Service/Ingress, sync-wave 4) —
  raw-манифесты в `templates/demo/gateway-demo.yaml`, закрыт OIDC-gateway
  (только при включённом gateway);
- `tenant-onboarding-manager` (CronJob + ServiceAccount/ClusterRole/
  ClusterRoleBinding + Secret/ConfigMap, sync-wave 3/4) — raw-манифесты в
  `templates/tenant-onboarding-manager.yaml`; создаёт ресурсы для namespace
  с лейблом `tenant.platform/tenant=true`;
- `user-onboarding-manager` (Deployment + CRD `PlatformUser` + RBAC + Secret,
  sync-wave 1/2/4) и Application `<name>-users` (sync-wave 5) — raw-манифесты
  в `templates/platform-user-crd.yaml`, `templates/user-onboarding-manager.yaml`
  и `templates/users-app.yaml`; GitOps-онбординг пользователей из
  `live/<name>/users`.

Внутри `openldap` (chart `openldap-stack-ha`) дополнительно поднимаются:

- `StatefulSet` `<name>-openldap` — сам каталог;
- `Deployment` `<name>-openldap-phpldapadmin` + `Service`
  `<name>-openldap-phpldapadmin:80` — веб-панель phpLDAPadmin
  (`phpldapadmin.enabled: true` в `values/openldap.yaml`). Наружу не
  публикуется: доступ через port-forward. Подчарт жёстко задаёт адрес сервера
  как `<release>.<namespace>` (`core-openldap.core` для экземпляра `core`) и
  StartTLS (`tls: true`, порт 389), поэтому панель обязана жить в том же
  namespace, что и каталог; при префиксе release'а адрес подхватывается
  автоматически.

Внутри `keycloak` (chart `keycloakx`) дополнительно создаётся:

- `Secret` `<name>-keycloak-realm-import` с файлом `platform-realm.json` — описание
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
│   ├── keycloak.yaml              # values чарта keycloakx
│   ├── oauth2-proxy.yaml          # values чарта oauth2-proxy (OIDC-gateway)
│   └── apisix.yaml                # values чарта apisix (gateway + OPA-плагин)
├── values.example.yaml            # шаблон оверлея инстанса (см. live/)
├── files/
│   ├── openldap/
│   │   └── directory.ldif         # каталог: ou=users/ou=groups + platform-admin (tpl, шаблон)
│   ├── keycloak/
│   │   └── platform-realm.json    # realm platform + LDAP + клиенты gateway/iceberg (tpl)
│   └── opa/
│       ├── iceberg.rego           # политика OPA: JWT Keycloak + группы (tpl)
│       └── iceberg_test.rego      # unit-тесты tenant/namespace RBAC
├── scripts/
│   ├── gen-cookie-secret.sh
│   ├── keycloak-ensure-iceberg-client.sh
│   └── sync-child-values.sh
└── templates/
    ├── _helpers.tpl               # core.name/core.prefixed/core.host/* + рендер values
    ├── namespace.yaml
    ├── project.yaml               # sourceRepos: "*"
    ├── seaweedfs-app.yaml         # repoURL/chart/targetRevision/releaseName/syncPolicy
    ├── openldap-app.yaml
    ├── keycloak-postgresql-app.yaml
    ├── keycloak-app.yaml
    ├── oauth2-proxy-app.yaml
    ├── apisix-app.yaml            # Application apisix (gateway перед метастором)
    ├── iceberg-metastore-app.yaml
    ├── opa/
    │   └── opa.yaml               # OPA-сервер + политика (raw-манифесты)
    └── demo/
        └── gateway-demo.yaml      # демо-сервис за OIDC-gateway (raw-манифесты)
```

Оверлеи конкретных инстансов лежат **вне чарта** — `live/<name>/values.local.yaml`
(папка = `common.name`), см. `live/README.md`.

Служебные скрипты (в `scripts/`): `sync-child-values.sh` сверяет наш values-файл
с upstream-дефолтами, `gen-cookie-secret.sh` генерирует `cookieSecret` для
oauth2-proxy в требуемом формате (32 байта base64url),
`keycloak-ensure-iceberg-client.sh` создаёт/обновляет клиента `iceberg` в
существующем realm.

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

- **name** — имя экземпляра: namespace, имя AppProject, префикс имён
  Application/release'ов и публичных хостов. Должно быть уникальным в
  кластере; DNS-label, максимум 24 символа (валидируется хелпером `core.name`);
- **domain** — домен публичных Ingress-хостов `<name>-<service>.<domain>`;
- **hosts** — необязательные явные override'ы хостов (`demoHost`,
  `keycloakHost`, `icebergHost`) для реального DNS;
- **S3** (`accessKey`, `secretKey`, `bucket`, `region`, `endpoint`) —
  используются SeaweedFS (`s3.credentials.admin`, `s3.createBuckets`) и
  Iceberg (`catalog.s3.*`, `catalog.warehouse = s3://<bucket>/warehouse`).
  `endpoint` по умолчанию пуст: Iceberg ходит в S3-шлюз этого экземпляра
  (`http://<name>-seaweedfs-s3:8333`); задавайте его только для внешнего S3;
- **imagePullSecret** — `iceberg-metastore` (`imagePullSecrets`) и
  `seaweedfs` (`global.imagePullSecrets`); остальные чарты тянут публичные
  образы;
- **StorageClass** — во все PVC дочерних чартов;
- **openldap** (`domain`, `serviceName`, `adminPassword`, `configPassword`,
  `storageSize`) — чарт `openldap-stack-ha` (включая встроенную веб-панель
  phpLDAPadmin). `serviceName` — адрес каталога для LDAP-провайдера Keycloak;
  пусто -> `<name>-openldap`;
- **keycloak** (`realm`, `adminUser`, `adminPassword`, `database`, `dbUser`,
  `dbPassword`, `storageSize`) — чарты `keycloakx` и `postgres` для Keycloak.
  `realm` — realm с LDAP-федерацией (имя файла импорта тоже собирается из него);
- **gateway** (`enabled`, `httpPort`, `clientId`, `clientSecret`,
  `cookieSecret`, `allowedGroups`) — OIDC-gateway: чарт `oauth2-proxy`
  (issuer/redirect/секреты), Ingress Keycloak (`values/keycloak.yaml`) и
  демо-сервис (`templates/demo/`). Публичные хосты не задаются: они
  собираются из `common.domain` как `<name>-demo.<domain>` (callback) и
  `<name>-keycloak.<domain>` (issuer) либо берутся из `common.hosts.*`;
- **apisix** (`enabled`, `path`, `ingress.enabled`, `opa.image.*`) — gateway
  перед `iceberg-metastore`: чарт `apisix` (standalone-маршрут, Ingress через
  ingress-nginx) и raw-манифесты OPA (`templates/opa/opa.yaml`). Публичный
  хост — `<name>-iceberg.<domain>`, `path` — префикс Iceberg REST API (`/v1`);
- **demo** (`enabled`, `image.*`) — демо-сервис за gateway.

Всё остальное (образ и тег iceberg, PVC-размеры SeaweedFS, PostgreSQL) —
в файлах соответствующих дочерних чартов, потому что это не общие значения.

### Оверлеи и секреты

В общих файлах чарта (`values.yaml`, `values/*.yaml`) секретов нет: там стоят
плейсхолдеры `CHANGE_ME`. Реальные значения задаются в
`live/<name>/values.local.yaml` (dev-стенд коммитится в git) через оверлеи
`icebergMetastore.values`, `seaweedfs.values`, `openldap.values`,
`keycloakPostgresql.values` и `keycloak.values` (структура — как у дочернего
чарта), а также `gateway.values` для oauth2-proxy и `apisix.values` для
APISIX. Оверлей накладывается поверх отрендеренного файла через
`mergeOverwrite`.

> Списки (`volume.dataDirs`, `ingress.hosts`, ...) `mergeOverwrite` заменяет
> целиком, а не поэлементно.

## Предпосылки

1. **ArgoCD** установлен в кластере.
2. Чарт `iceberg-metastore` тянется из **публичного** OCI-реестра GHCR:
   креды не нужны, но репозиторий зарегистрирован в ArgoCD как OCI
   (`enableOCI=true`, без `username`/`password`). `repoURL` приложения
   указывает на полный путь чарта:
   ```
   oci://ghcr.io/kmor76/charts/iceberg-metastore
   ```
   Точная команда — в `DEPLOYMENT.md`, «Шаг 1.1».
3. В ArgoCD зарегистрированы публичные helm-репозитории:
   `https://seaweedfs.github.io/seaweedfs/helm`,
   `https://jp-gouin.github.io/helm-openldap`,
   `https://codecentric.github.io/helm-charts`,
   `https://groundhog2k.github.io/helm-charts`,
   `https://apache.github.io/apisix-helm-chart`.
4. Все образы платформы **публичные** (GHCR, Docker Hub, quay.io), поэтому
   pull-секрет не обязателен: `common.imagePullSecret` по умолчанию пуст.
   Для приватного зеркала создайте Secret заранее в namespace `<name>`
   и укажите его имя:
   ```bash
   kubectl create ns <name>
   kubectl -n <name> create secret docker-registry regcred \
     --docker-server=ghcr.io \
     --docker-username=<login> \
     --docker-password=<PAT>
   ```
   Имя секрета настраивается: `common.imagePullSecret`.
5. В кластере установлен **ingress-nginx** — APISIX публикуется через него
   (`common.apisix.ingress.enabled`). Umbrella-чарт контроллер не разворачивает.

## Установка

```bash
# 1. Оверлей инстанса (папка = common.name; dev-стенд коммитится в git)
cp deploy/core/values.example.yaml live/core/values.local.yaml
$EDITOR live/core/values.local.yaml   # common.name/domain, s3 ключи, pg-пароль

# 2. Проверка
helm lint deploy/core
helm template deploy/core -f live/core/values.local.yaml

# 3. Применить (создаст Namespace, AppProject, Application'ы, OPA и демо-сервис
#    при включённых common.apisix.enabled / common.gateway.enabled)
helm template deploy/core -f live/core/values.local.yaml | kubectl apply -f -
```

Либо использовать как root-приложение ArgoCD: `repoURL` = git-репозиторий,
`path` = `deploy/core`, `type` = `helm`, и то же значение `values`.

### Несколько экземпляров одновременно (в т.ч. из разных веток)

Экземпляр полностью задаётся `common.name`: он же namespace, имя AppProject,
префикс Application/release'ов и публичных хостов. Поэтому второй экземпляр —
это просто второй root-Application:

```bash
# core-umbrella из master -> namespace core   (common.name: core)
argocd app create core-umbrella \
  --repo https://github.com/kmor76/platform.git \
  --path deploy/core --revision master \
  --dest-server https://kubernetes.default.svc \
  --dest-namespace argocd --project default --sync-policy automated --set-finalizer \
  --values-literal-file live/core/values.local.yaml

# core2-umbrella из ветки feat/... -> namespace core2   (common.name: core2)
argocd app create core2-umbrella \
  --repo https://github.com/kmor76/platform.git \
  --path deploy/core --revision feat/my-branch \
  --dest-server https://kubernetes.default.svc \
  --dest-namespace argocd --project default --sync-policy automated --set-finalizer \
  --values-literal-file live/core2/values.local.yaml
```

`common.name` задаётся **в файле** values (`live/core2/values.local.yaml`), а не
флагом `--helm-set`: root-приложение получает его через `valuesObject`, и
значения файла и флага не расходятся.

`live/<name>/values.local.yaml` — тот же формат, что
`live/core/values.local.yaml`, но с другим `common.name`. **Требование:**
ветка, указанная в `--revision`, должна содержать уже переработанный чарт
(`common.name`); иначе она отрендерит старые жёсткие имена и столкнётся с
первым экземпляром.

Проверка изоляции двух экземпляров без кластера:

```bash
helm template a deploy/core -f live/core/values.local.yaml  > /tmp/a.yaml
helm template b deploy/core -f live/core2/values.local.yaml > /tmp/b.yaml
# имена Application/Namespace/хостов не должны пересекаться
grep -E '^  (name|namespace): ' /tmp/a.yaml | sort -u
grep -E '^  (name|namespace): ' /tmp/b.yaml | sort -u
```

> **`valuesObject` root-приложения — снимок.** ArgoCD хранит переданные при
> создании значения в `spec.source.helm.valuesObject`; правки
> `live/<name>/values.local.yaml` на диске туда не попадают. После изменения
> файла (в том числе при включении `common.gateway.enabled`) обновите
> root-приложение:
> `argocd app set core-umbrella --values-literal-file ...` — см. `DEPLOYMENT.md`,
> «Обновить значения root-приложения».

> **Финализатор root-приложения.** При создании через CLI добавьте
> `--set-finalizer`: тогда у `core-umbrella` появится
> `resources-finalizer.argocd.argoproj.io` и удаление root-приложения
> каскадно снесёт Namespace, AppProject, дочерние Application и их ресурсы.
> Без этого флага (и без `metadata.finalizers` в манифесте, если создаёте
> `kubectl apply`) `kubectl delete app core-umbrella` удалит только сам
> объект Application. Подробности и порядок ручной очистки —
> `DEPLOYMENT.md`, раздел «Удаление экземпляра».

> **Миграция 0.1.0 → 0.2.0.** `common.postgres.*`,
> `common.seaweedfsStorage.*` и `icebergMetastore.image.*` удалены. Пароль
> PostgreSQL теперь задаётся как `icebergMetastore.values.catalog.jdbc.password`,
> размеры PVC SeaweedFS — в `values/seaweedfs.yaml`, образ — в
> `values/iceberg-metastore.yaml`. Старые ключи в
> `live/<name>/values.local.yaml` игнорируются, их нужно перенести.
>
> **Миграция 0.2.0 → 0.3.0.** Ключи `icebergMetastore.{repoURL,chart,
> targetRevision,releaseName}`, `seaweedfs.{...}` и блок `syncPolicy` удалены
> из `values.yaml` — они перенесены в `templates/*-app.yaml`. Если вы
> переопределяли версию чарта или syncPolicy через
> `live/<name>/values.local.yaml`, правьте теперь манифесты соответствующих
> `Application`.
>
> **Миграция 0.12.0 → 0.13.0 (breaking, multi-instance).**
> `common.namespace` и `common.project` заменены на `common.name`;
> `common.gateway.host`, `common.gateway.keycloakHost` и `common.apisix.host`
> удалены — хосты вычисляются из `common.domain` как
> `<name>-<service>.<domain>` (override — `common.hosts.*`).
> `common.s3.endpoint` и `common.openldap.serviceName` по умолчанию пусты и
> выводятся из `common.name`. **Следствие:** у существующего экземпляра
> переименовываются все release'ы и ресурсы (`seaweedfs` → `core-seaweedfs`
> и т.д.), поэтому ArgoCD пересоздаст StatefulSet'ы вместе с PVC — данные
> (SeaweedFS, Keycloak/PostgreSQL, LDAP, Iceberg PostgreSQL) не переносятся.
> Для чистого перехода: удалить root-приложение и namespace, затем развернуть
> заново (см. `DEPLOYMENT.md`, «Переход на 0.13.0»).
>
> **Миграция 0.16.0 → 0.17.0 (breaking, API-группа `PlatformUser`).**
> Группа `platform.gitflic.ru` заменена на `platform.openlh.dev`: CRD
> `platformusers.platform.openlh.dev`, ClusterRole с новым `apiGroups`,
> финализатор и лейблы контроллера. Образ `user-onboarding-manager` —
> `0.2.0`. Старый CRD ArgoCD не удалит (`Prune=false`), его нужно снести
> вручную после синка — порядок в `deploy/users/README.md`,
> «Миграция 0.16.0 → 0.17.0».

ArgoCD сам синкает приложения; порядок обеспечивается sync-wave.

## Обновление версии дочернего чарта

1. Изменить `targetRevision` в манифесте приложения:
   `templates/seaweedfs-app.yaml`, `templates/iceberg-metastore-app.yaml` и т.д.
2. Обновить `values/<chart>.yaml` под новый `values.yaml` чарта. Сверка:

   ```bash
   deploy/core/scripts/sync-child-values.sh seaweedfs 4.54.0
   deploy/core/scripts/sync-child-values.sh iceberg-metastore 0.2.0
   deploy/core/scripts/sync-child-values.sh openldap 4.3.3
   deploy/core/scripts/sync-child-values.sh keycloak 7.4.0
   deploy/core/scripts/sync-child-values.sh keycloak-postgresql 1.6.10
   deploy/core/scripts/sync-child-values.sh oauth2-proxy 10.7.4
   deploy/core/scripts/sync-child-values.sh apisix 3.1.0
   ```

   Скрипт ничего не перезаписывает: он скачивает upstream-чарт и печатает
   diff «upstream defaults vs наш файл». Перенесите изменения вручную,
   сохранив строки, помеченные `LOCAL:`.

## Проверка после синка

```bash
kubectl -n <name> get pods
kubectl -n <name> get svc <name>-iceberg-metastore <name>-seaweedfs-s3 <name>-apisix-gateway <name>-opa
kubectl -n <name> get ingress

# REST API метастора напрямую
kubectl -n <name> port-forward svc/<name>-iceberg-metastore 8181:8181 &
curl http://localhost:8181/v1/config

# Iceberg REST API через APISIX (внутри кластера; нужен bearer-токен)
kubectl -n <name> port-forward svc/<name>-apisix-gateway 9080:80 &
TOKEN="$(curl -s -X POST \
  http://<name>-keycloak.<domain>:<common.gateway.httpPort>/realms/<realm>/protocol/openid-connect/token \
  -d client_id=iceberg -d grant_type=password \
  -d username=platform-admin -d password=platform-admin | jq -r .access_token)"
curl -H "Authorization: Bearer ${TOKEN}" http://localhost:9080/v1/config

# Iceberg REST API через ingress-nginx (при common.apisix.ingress.enabled=true)
curl -s -H "Authorization: Bearer ${TOKEN}" \
  http://<name>-iceberg.<domain>:<common.gateway.httpPort>/v1/config

# OPA: политика разрешает GET /v1/config при валидном токене и группе
kubectl -n <name> port-forward svc/<name>-opa 8181:8181 &
curl -s -X POST http://localhost:8181/v1/data/iceberg \
  -H 'Content-Type: application/json' \
  -d "$(jq -n --arg t "${TOKEN}" '{input:{request:{method:"GET",path:"/v1/config",headers:{authorization:("Bearer " + $t)}}}}')" | jq .

# Каталог LDAP (bind администратором; пароль — common.openldap.adminPassword)
kubectl -n <name> port-forward svc/<name>-openldap 389:389 &
ldapsearch -x -H ldap://localhost:389 -D "cn=admin,dc=<domain>,dc=<tld>" -w '<пароль>' -b "dc=<domain>,dc=<tld>"

# Веб-панель каталога (phpLDAPadmin, сервис <name>-openldap-phpldapadmin:80)
kubectl -n <name> port-forward svc/<name>-openldap-phpldapadmin 8080:80 &
# затем http://localhost:8080/ — вход: DN "cn=admin,dc=<domain>,dc=<tld>"
# и пароль common.openldap.adminPassword

# Keycloak (сервис <name>-keycloak-http, внутри — порт 80)
kubectl -n <name> port-forward svc/<name>-keycloak-http 8080:80 &
curl -s http://localhost:8080/realms/master/.well-known/openid-configuration

# LDAP-федерация: пользователь каталога должен получить токен Keycloak.
# Единственная встроенная учётка — platform-admin (пароль = логин).
curl -s -X POST http://localhost:8080/realms/platform/protocol/openid-connect/token \
  -d client_id=admin-cli -d grant_type=password \
  -d username=platform-admin -d password=platform-admin | head -c 120
```

`<domain>`/`<tld>` — из `common.openldap.domain` (например `platform.local` →
`dc=platform,dc=local`).

### LDAP-федерация в Keycloak

Realm `platform` (имя — `common.keycloak.realm`) создаётся при первом старте
Keycloak из `files/keycloak/platform-realm.json`. В нём объявлен
LDAP-провайдер `openldap`:

- адрес — `ldap://<name>-openldap:389` (`common.openldap.serviceName`, по умолчанию префикс экземпляра);
- bind — `cn=admin,dc=...` с паролем `common.openldap.adminPassword`;
- пользователи — `ou=users,dc=...` (атрибут логина `uid`, UUID `entryUUID`);
- группы — `groupOfNames` в `ou=groups,dc=...` (по одному `member`);
- `importEnabled: false`, `editMode: READ_ONLY` — **пользователи не
  импортируются в БД Keycloak**, они читаются из каталога на лету, пароли
  проверяются bind'ом в LDAP.

Каталог при первом старте создаётся из `files/openldap/directory.ldif`
(`customLdifFiles` в `values/openldap.yaml`) — дефолтное дерево Bitnami
(`user01`/`user02`/`readers`) не создаётся. При деплое создаётся только
глобальная учётка `platform-admin` (пароль = логин, `mail` —
`platform-admin@<domain>`); она состоит в одноимённой группе.

| Пользователь / группа | email |
|---|---|
| `platform-admin` | `platform-admin@<domain>` |

Tenant-учётки (`<tenant>-admin`/`-member`/`-consumer`) деплой не создаёт:
LDAP-группы заводит `tenant-onboarding-manager` по namespace тенанта, а
пользователей и членства — `user-onboarding-manager` из `PlatformUser`
(`live/<name>/users`).

### OIDC-gateway (oauth2-proxy + ingress-nginx)

Демо-сервис закрыт аутентификацией Keycloak без изменения самого сервиса.
Схема — стандартный для ingress-nginx **forward-auth**:

```
браузер ─► ingress-nginx (NodePort 30080)
             ├─ <name>-demo.<domain>/      ─► <name>-gateway-demo (http-https-echo)
             │    auth-url                 ─► <name>-oauth2-proxy /oauth2/auth
             │                                 нет сессии → 302 на /oauth2/start
             ├─ <name>-demo.<domain>/oauth2/* ─► <name>-oauth2-proxy:80
             │                                 OIDC → http://<name>-keycloak.<domain>:<httpPort>/realms/<realm>
             └─ <name>-keycloak.<domain>/*  ─► <name>-keycloak-http:80 (логин, admin console)
```

`oauth2-proxy` (chart `10.7.4`, образ `v7.15.6`) запущен в режиме
`provider=oidc` и собственного upstream не имеет (`file:///dev/null`): после
успешной проверки ingress-nginx сам проксирует запрос в целевой сервис и
добавляет заголовки `X-Auth-Request-User/Preferred-Username/Email/Groups`
(`auth-response-headers`). У LDAP-федерации `X-Auth-Request-User` — это claim
`sub` (`f:<provider-id>:<uid>`), а чистый логин приходит в
`X-Auth-Request-Preferred-Username`.

Что задаётся в `common.gateway.*` (см. `values.example.yaml`):

| Ключ | Назначение |
|---|---|
| `host` (вычисляется) | публичный хост демо и `redirect_uri` (`http://<name>-demo.<domain>:<httpPort>/oauth2/callback`); override — `common.hosts.demoHost` |
| `keycloakHost` (вычисляется) | публичный хост Keycloak; из него собирается OIDC issuer; override — `common.hosts.keycloakHost` |
| `httpPort` | публичный порт ingress-nginx (`30080` — NodePort 80) |
| `clientId` / `clientSecret` | OIDC-клиент `gateway` в realm `platform` |
| `cookieSecret` | `--cookie-secret` oauth2-proxy; генерируется `deploy/core/scripts/gen-cookie-secret.sh` (32 байта base64url) |
| `allowedGroups` | если не пусто — пускаем только эти группы realm (`--allowed-group`) |

Хосты должны резолвиться и снаружи, и изнутри кластера: `oauth2-proxy` тянет
discovery по публичному issuer. Для доступа по IP без DNS удобно nip.io:
`common.domain: <IP-ноды>.nip.io` даёт `<name>-demo.<IP>.nip.io` и
`<name>-keycloak.<IP>.nip.io`.

Проверка:

```bash
# 1. issuer через ingress (должен совпасть с oidc-issuer-url)
curl -s http://<name>-keycloak.<IP>.nip.io:30080/realms/platform/.well-known/openid-configuration | jq .issuer

# 2. без сессии демо отдаёт 302 на Keycloak
curl -si http://<name>-demo.<IP>.nip.io:30080/ | head -5

# 3. вход пользователем каталога и запрос с cookie (демо вернёт заголовки)
curl -sc /tmp/c.jar -s -o /dev/null \
  "http://<name>-demo.<IP>.nip.io:30080/oauth2/start?rd=%2F"
curl -sb /tmp/c.jar http://<name>-demo.<IP>.nip.io:30080/ | jq '.headers'
# ожидаемо в headers (вход platform-admin):
#   X-Auth-Request-Preferred-Username: platform-admin,
#   X-Auth-Request-User: f:<provider-id>:platform-admin,
#   X-Auth-Request-Email: platform-admin@<domain>,
#   X-Auth-Request-Groups: platform-admin
```

> Для интерактивной проверки проще открыть
> `http://<name>-demo.<IP>.nip.io:30080/` в
> браузере: он уйдёт на страницу логина Keycloak, после входа вернётся на демо.

Ограничения:

- **Нет TLS.** `cookie-secure=false`, трафик и `clientSecret` идут по HTTP.
  Это только для dev-стенда; для реального использования — TLS на ingress и
  `cookie-secure=true` (тогда же обновите `redirectUris` клиента на `https`).
- **`emailVerified=false` у LDAP-пользователей.** Read-only федерация не
  заполняет `email_verified`, поэтому oauth2-proxy запускается с
  `--insecure-oidc-allow-unverified-email=true`: адрес считается доверенным,
  потому что приходит из каталога. Включайте флаг осознанно.
- **`auth-url` идёт на Service, не на публичный хост.** `auth-url` —
  внутренний subrequest nginx: он обращается к
  `<name>-oauth2-proxy.<name>.svc.cluster.local`, потому что порт 80 на IP ноды
  не слушается (NodePort — 30080). `auth-signin`, наоборот, браузерный адрес и
  содержит публичный порт.
- **`whitelist-domain` задан с `:*`.** Редирект после логина приходит с портом
  (`http://<host>:30080/...`); валидатор oauth2-proxy принимает порт, только
  если он разрешён в whitelist.
- **Keycloak публикуется на том же ingress.** Admin Console доступен по
  `http://<keycloakHost>:<httpPort>/admin`; при необходимости ограничьте
  источник (`nginx.ingress.kubernetes.io/whitelist-source-range`).
- **`sslRequired=none` в realm.** Задан явно, чтобы не зависеть от дефолта
  (`external`). За ingress-nginx проверка смотрит адрес непосредственного
  клиента (пода ingress), а не `X-Forwarded-For`, поэтому на практике HTTP
  работает и с `external`; `none` просто фиксирует поведение dev-стенда.
- **Клиент `gateway` создаётся только при импорте realm.** `--import-realm`
  не трогает существующий realm, поэтому на уже развёрнутом стенде используйте
  команду из `DEPLOYMENT.md` («Клиент Keycloak для gateway»).

### APISIX gateway + OPA перед iceberg-metastore

APISIX разворачивается чартом `apisix` 3.1.0 (APISIX 3.21.0) в
**standalone**-режиме: без etcd и Admin API, маршрут описан декларативно в
`values/apisix.yaml`. Внешний вход — существующий ingress-nginx:

```
клиент ─► ingress-nginx (NodePort 30080)
            └─ <name>-iceberg.<domain>/v1/* ─► Service <name>-apisix-gateway:80
                                              └─ APISIX (route /v1/*)
                                                   ├─ плагин opa ─► Service <name>-opa:8181
                                                   │                  (политика iceberg.rego)
                                                   └─ upstream ───► <name>-iceberg-metastore:8181
```

Что настраивается:

| Ключ | Назначение |
|---|---|
| `common.apisix.enabled` | включить Application `apisix` и raw-манифесты OPA |
| `common.domain` | домен публичных хостов; для APISIX даёт `<name>-iceberg.<domain>` (override — `common.hosts.icebergHost`); обязателен при включённом Ingress |
| `common.apisix.path` | префикс, который публикует ingress-nginx и проксирует APISIX (`/v1`) |
| `common.apisix.ingress.enabled` | создать Ingress через ingress-nginx |
| `common.apisix.opa.image.*` | образ OPA-сервера |
| `common.apisix.opa.auth.enabled` | включить JWT-проверку в OPA (по умолчанию `true`; выключить — `false` в `live/<name>/values.local.yaml`) |
| `common.apisix.opa.auth.issuer` | issuer Keycloak; пусто — собирается из `common.domain` и `common.keycloak.realm` |
| `common.apisix.opa.auth.jwksUrl` | JWKS Keycloak; пусто — внутренний Service `<name>-keycloak-http` |
| `common.apisix.opa.auth.audience` | ожидаемый `aud` токена (`iceberg`) |
| `common.apisix.opa.auth.clientId` | ожидаемый `azp` и clientId Keycloak (`iceberg`) |

Маршрут APISIX (`apisix.deployment.standalone.config`) проксирует только
`/v1/*` на `<name>-iceberg-metastore.<name>.svc.cluster.local:8181` и вызывает
плагин `opa` с `host: http://<name>-opa.<name>.svc.cluster.local:8181` и
`policy: iceberg`.

OPA-сервер — raw-манифесты `templates/opa/opa.yaml`:
`Deployment`/`Service` `<name>-opa`, политика монтируется из ConfigMap
`<name>-opa-policy`
(файл `files/opa/iceberg.rego`). Плагин APISIX обращается к
`/v1/data/iceberg` и ожидает объект с полем `allow`.

OPA запускается с `--set decision_logs.console=true`: каждое решение
(`input` + `result`: `allow`/`reason`/`status_code`) печатается в stdout пода.
Смотреть: `kubectl -n <name> logs deploy/<name>-opa` (или `logs -f`). Это удобный способ
разобрать живой 401/403 от APISIX. **В `input` попадает заголовок
`authorization` в открытом виде** (полный JWT), поэтому в продакшене логи
включайте только вместе с маскировкой (`decision_logs.mask_decision`).

Политика `files/opa/iceberg.rego` требует **JWT Keycloak**:

- токен берётся из `Authorization: Bearer <jwt>`;
- OPA проверяет подпись по JWKS Keycloak (`io.jwt.decode_verify`), а также
  `iss`, `aud` и `azp`;
- JWKS кэшируется в OPA на `common.apisix.opa.auth.jwksCacheSeconds`;
- группы: `<tenant>-admin`/`<tenant>-member` — read/write в namespace тенанта, `<tenant>-consumer` — read-only в `<tenant>-public`;
- `platform-admin` — создание/drop namespace и properties (без доступа к данным);
- `OPTIONS` (CORS preflight) разрешён без токена;
- нет/битый/просроченный токен — `401` + `WWW-Authenticate: Bearer`;
- валидный токен без нужной группы или запрещённый метод — `403`.

Токен выпускает Keycloak-клиент `iceberg`. В realm JSON он объявлен для
свежих установок; на уже работающем стенде клиента создаёт скрипт:

```bash
ADMIN_PASSWORD='<common.keycloak.adminPassword>' \
  deploy/core/scripts/keycloak-ensure-iceberg-client.sh
```

Клиент публичный с `directAccessGrantsEnabled=true` — только для dev-проверок.
В production используйте authorization code + PKCE или confidential client.

Проверка:

```bash
# Поды и сервисы
kubectl -n <name> get pods | grep -E 'apisix|opa'
kubectl -n <name> get svc <name>-apisix-gateway <name>-opa
kubectl -n <name> get ingress <name>-apisix

# Решения OPA по живому трафику (decision_logs.console=true в templates/opa/opa.yaml)
kubectl -n <name> logs -f deploy/<name>-opa

# Токен Keycloak (встроенная учётка platform-admin)
TOKEN="$(curl -s -X POST \
  http://<name>-keycloak.<domain>:<common.gateway.httpPort>/realms/<realm>/protocol/openid-connect/token \
  -d client_id=iceberg -d grant_type=password \
  -d username=platform-admin -d password=platform-admin \
  | jq -r .access_token)"

# Через ingress-nginx
curl -s -H "Authorization: Bearer ${TOKEN}" \
  http://<name>-iceberg.<domain>:<common.gateway.httpPort>/v1/config

# Без токена — 401
curl -si http://<name>-iceberg.<domain>:<common.gateway.httpPort>/v1/config | head -5

# Проверка tenant-роли: нужен пользователь из PlatformUser с группой
# <tenant>-consumer (логин/пароль — из Secret platform-user-<uid>).
CONSUMER_TOKEN="$(curl -s -X POST \
  http://<name>-keycloak.<domain>:<common.gateway.httpPort>/realms/<realm>/protocol/openid-connect/token \
  -d client_id=iceberg -d grant_type=password \
  -d username='<user>' --data-urlencode 'password=<password>' \
  | jq -r .access_token)"
curl -si -X POST -H "Authorization: Bearer ${CONSUMER_TOKEN}" \
  http://<name>-iceberg.<domain>:<common.gateway.httpPort>/v1/namespaces | head -5

# OPA напрямую: headers должны быть внутри input
kubectl -n <name> port-forward svc/<name>-opa 8181:8181 &
curl -s -X POST http://localhost:8181/v1/data/iceberg \
  -H 'Content-Type: application/json' \
  -d "$(jq -n --arg t "${TOKEN}" '{input:{request:{method:"GET",path:"/v1/config",headers:{authorization:("Bearer " + $t)}}}}')" | jq .
```

> **Токен и группы.** Клиент `admin-cli` не подходит для проверки групп: у него
> нет default scopes realm, поэтому в токене нет `groups`. Используйте клиент
> `iceberg`, созданный скриптом выше. Токен должен содержать нужную группу:
> `groups: ["platform-admin"]` для встроенной учётки или
> `groups: ["<tenant>-member"]` для пользователя из `PlatformUser`; также
> `aud: "iceberg"` (строка или массив).

> **TRACE — особый случай.** Nginx (и ingress-nginx, и OpenResty под APISIX)
> отклоняет метод `TRACE` сам, до Lua-маршрутизации, и возвращает `405`.
> Поэтому OPA для `TRACE` не вызывается. Для проверки отказа OPA используйте
> метод, который nginx пропускает, но которого нет в `allowed_methods`
> политики, например `PROPFIND` с валидным токеном.

Ограничения:

- **Один standalone-релиз APISIX на namespace.** Чарт создаёт ConfigMap с
  фиксированным именем `apisix.yaml`, поэтому второй standalone-релиз APISIX в
  одном namespace конфликтует. Разные экземпляры core живут в разных
  namespace, поэтому друг другу не мешают.
- **Admin API выключен** (`apisix.admin.enabled: false`): маршруты меняются
  только через Git/standalone-конфиг. Admin-ключи в `values/apisix.yaml` —
  стабильные заглушки, чтобы ArgoCD не генерировал новый Secret на каждом
  рендере.
- **Нет TLS.** Ingress и APISIX работают по HTTP, как и остальной dev-стенд.
- **JWT обязателен.** Все запросы к `/v1*`, кроме `OPTIONS`, должны нести
  `Authorization: Bearer <jwt>` от клиента `iceberg`. Без токена — `401`.
- **Группы и права.** `<tenant>-admin`/`<tenant>-member` могут читать и писать
  только `<tenant>-private`/`<tenant>-public`; `<tenant>-consumer` — только
  читать `<tenant>-public`. `platform-admin` управляет namespace, но не читает
  данные тенантов.
- **Зависимость от Keycloak.** OPA проверяет подпись по JWKS Keycloak. JWKS
  кэшируется на `common.apisix.opa.auth.jwksCacheSeconds`; если Keycloak
  недоступен дольше TTL и кэш пуст, запросы закрываются (`401`).
- **Клиент для существующего realm.** Realm JSON импортируется только при
  создании realm; на работающем стенде клиента `iceberg` создаёт
  `scripts/keycloak-ensure-iceberg-client.sh`.
- **Изменение политики OPA** подхватывается после rollout пода `opa`;
  Deployment содержит checksum-аннотацию **отрендеренной** политики, поэтому
  перезапуск вызывает и правка `files/opa/iceberg.rego`, и изменение
  `common.apisix.opa.auth.*` (они подставляются в политику через `tpl`).
- **Decision logs пишут JWT в лог.** `decision_logs.console=true` печатает
  `input` целиком, включая `authorization: Bearer <jwt>` в открытом виде.
  На dev-стенде это осознанный компромисс ради отладки; в продакшене включайте
  только с маскировкой (`decision_logs.mask_decision`) или не включайте вовсе.
- **Ingress-nginx должен быть установлен заранее** — umbrella-чарт его не
  разворачивает.

### tenant-onboarding-manager

CronJob `core-tenant-onboarding-manager` (raw-манифесты
`templates/tenant-onboarding-manager.yaml`) находит Kubernetes namespace с
лейблом `tenant.platform/tenant=true` и идемпотентно создаёт:

1. LDAP-группы `<tenant>-admin`, `<tenant>-member`, `<tenant>-consumer` в
   `ou=groups,<LDAP_ROOT>`;
2. S3-бакеты `<tenant>-private` и `<tenant>-public`;
3. IAM-группы `<tenant>-admin`, `<tenant>-member` и `<tenant>-consumer` +
   managed policy из шаблонов `files/s3-policies/`, привязанные к
   одноимённым группам. `<tenant>-admin` получает тот же RW-доступ, что и
   member;
4. Iceberg namespaces `<tenant>-private` и `<tenant>-public` с `location`
   `s3://<tenant>-private` и `s3://<tenant>-public`.

LDAP-группы создаются через LDAP API, поэтому пересоздавать PVC OpenLDAP
(как для `customLdifFiles`) не нужно. `groupOfNames` не допускает пустую
группу, поэтому новая группа получает технический
`member: cn=dummy,<LDAP_ROOT>`; `user-onboarding-manager` убирает заглушку
при добавлении реального пользователя и возвращает её, когда участников не
остаётся. Старые заглушки `cn=admin` он заменяет на `cn=dummy` при следующем
reconcile.

Включается `common.tenantOnboardingManager.enabled` (по умолчанию `true`).
Расписание — `common.tenantOnboardingManager.schedule` (`* * * * *`, раз в
минуту — минимальная гранулярность cron).
Образ — `images/tenant-onboarding-manager`, тег —
`common.tenantOnboardingManager.image.tag`.

Для multi-core задайте `common.tenantOnboardingManager.additionalLabelSelector:
"tenant.platform/core=core"` и в tenant-чарте `common.platformCore: core`:
тогда каждый менеджер обрабатывает только свои namespace'ы.

Статус пишется в аннотации namespace:

```text
tenant.platform/onboarding-status: ready|failed|in-progress
tenant.platform/onboarding-message: "<шаг>: <ошибка>"
tenant.platform/onboarding-ldap|s3|iam|iceberg: ready|failed
tenant.platform/onboarding-spec-hash: <sha256 шаблонов policy>
tenant.platform/onboarding-updated-at: <RFC3339>
```

Проверка:

```bash
kubectl -n <name> get cronjob <name>-tenant-onboarding-manager
kubectl -n <name> get jobs
kubectl -n <name> logs job/<job-name>
kubectl get ns <tenant> -o yaml | grep tenant.platform/onboarding

# S3/IAM (admin-ключ; внутри кластера или через port-forward)
aws --endpoint-url http://<name>-seaweedfs-s3.<name>.svc.cluster.local:8333 \
  s3api head-bucket --bucket <tenant>-private
aws --endpoint-url http://<name>-seaweedfs-s3.<name>.svc.cluster.local:8333 \
  iam list-groups
aws --endpoint-url http://<name>-seaweedfs-s3.<name>.svc.cluster.local:8333 \
  iam list-attached-group-policies --group-name <tenant>-member

# LDAP
kubectl -n <name> exec <name>-openldap-0 -- \
  ldapsearch -x -H ldap://localhost:389 \
  -D "cn=admin,dc=<domain>,dc=<tld>" -w '<пароль>' \
  -b "ou=groups,dc=<domain>,dc=<tld>" "(cn=<tenant>-*)"
```

Ограничения:

- **IAM-группы не связаны с LDAP автоматически.** Менеджер создаёт IAM-группы
  и policy, но не IAM-пользователей и не access keys. Пользователей и их
  членство создаёт `user-onboarding-manager` (см. раздел ниже). LDAP-группы и
  IAM-группы — разные сущности.
- **Bucket policy не создаются.** Policy привязана к IAM-группе, а бакеты
  перечислены в `Resource`.
- **У `<tenant>-admin` есть S3-доступ**: IAM-группа `<tenant>-admin` и policy
  `tenant-admin.json` дают RW в private/public. Для ранее созданных тенантов
  нужен повторный reconcile.
- **Iceberg `location` пока не используется текущим `JdbcCatalog`.**
  Namespace создаётся с location, но таблицы без явного `LOCATION` уходят в
  `s3://lakehouse/warehouse/...`. Для переноса таблиц в бакеты тенанта нужен
  `TenantJdbcCatalog` или explicit `LOCATION`.
- **Offboarding не реализован.** Снятие лейбла/удаление namespace не удаляет
  LDAP-группы, бакеты, IAM-объекты и Iceberg namespace.
- **SeaweedFS IAM API должен быть writable.** В `values/seaweedfs.yaml`
  добавлен `-iam.readOnly=false`; без него `CreateGroup`/`CreatePolicy`/
  `AttachGroupPolicy` возвращают отказ.
- **Менеджер использует admin-креды LDAP/S3.** Это высокие привилегии;
  Secret монтируется только в CronJob, pod работает non-root с read-only FS.
  При появлении NetworkPolicy разрешите egress только к OpenLDAP, SeaweedFS и
  Iceberg metastore.

Сборка образа (в CI это делает workflow `.github/workflows/images.yaml`,
публикует в GHCR с тегами версии, `sha-<short>` и `latest`):

```bash
cd images/tenant-onboarding-manager
docker build -t ghcr.io/kmor76/tenant-onboarding-manager:0.1.3 .
docker push ghcr.io/kmor76/tenant-onboarding-manager:0.1.3

cd ../user-onboarding-manager
docker build -t ghcr.io/kmor76/user-onboarding-manager:0.3.0 .
docker push ghcr.io/kmor76/user-onboarding-manager:0.3.0
```

Smoke-тест (создаёт тестовый namespace `onboardtest`, запускает Job из
CronJob и проверяет статус; опциональная очистка — `CLEANUP=yes`):

```bash
CORE_NAMESPACE=core TENANT=onboardtest \
  ./deploy/core/scripts/test-tenant-onboarding-manager.sh
```

### user-onboarding-manager (GitOps-онбординг пользователей)

Контроллер `core-user-onboarding-manager` (Deployment,
`templates/user-onboarding-manager.yaml`) наблюдает за CRD
`platformusers.platform.openlh.dev` в namespace `<name>-users` и
идемпотентно создаёт по ресурсу `PlatformUser`:

1. LDAP-пользователя `uid=<uid>,ou=users,<LDAP_ROOT>`;
2. членства в LDAP-группах `<tenant>-<role>`;
3. IAM-пользователя SeaweedFS `<uid>` и членства в IAM-группах
   `<tenant>-<role>`;
4. один S3 access key;
5. Secret `platform-user-<uid>` с LDAP- и S3-кредами.

Ресурсы `PlatformUser` лежат в оверлее инстанса — `live/<name>/users`
(kustomization + `<uid>.yaml`) — и синкаются Application `<name>-users`
(sync-wave 5). По умолчанию секреты в git не хранятся: `mode: generated`
генерирует их контроллер, `mode: external` читает `LDAP_PASSWORD` из
SealedSecret/SOPS. `credentials.password` — только для тестовых сценариев
(plaintext в git), в production не используйте.

Включается `common.userOnboardingManager.enabled` (по умолчанию `true`).
Образ — `images/user-onboarding-manager`, тег —
`common.userOnboardingManager.image.tag`. Namespace с пользователями —
`<name>-users`; источник Application задаётся в
`common.userOnboardingManager.users.{repoURL,path,revision}`. Пустой `path`
означает `live/<common.name>/users`; явный путь нужен только если несколько
core синкают один общий каталог.

Если несколько core смотрят в общий каталог, задайте
`common.userOnboardingManager.platformCore: <name>` и
`spec.platformCore: <name>` в каждом `PlatformUser`: контроллер обработает
только ресурсы своего core. При папке на каждый core фильтр не нужен.

После обновления на `tenant-onboarding-manager:0.1.2` существующие тенанты
пересоздадут IAM-группу `<tenant>-admin`: изменился `spec-hash` policy
(добавлен `tenant-admin.json`), поэтому CronJob не пропустит их как `ready`.

Проверка:

```bash
kubectl -n <name>-users get platformusers
kubectl -n <name>-users get platformuser <uid> -o yaml
kubectl -n <name>-users get secret platform-user-<uid>
kubectl -n <name> logs deploy/<name>-user-onboarding-manager
```

Smoke-тест (создаёт `PlatformUser` с uid `onboardtest-*` в уже
онборднутом тенанте и проверяет Secret):

```bash
CORE_NAMESPACE=core TENANT=tenant1 UID=onboardtest-user ROLE=member \
  ./deploy/core/scripts/test-user-onboarding-manager.sh
```

Ограничения:

- один S3 access key на пользователя; при членстве в нескольких тенантах он
  даёт объединение прав;
- `uid` должен быть уникален в пределах платформы и быть DNS-label
  (`[a-z0-9-]`, максимум 63 символа);
- Keycloak LDAP-федерация read-only, поэтому смена пароля через Keycloak не
  работает — пароль меняется ротацией Secret;
- `deletionPolicy: Disable` снимает доступы, но не удаляет LDAP/IAM-записи;
  `Delete` удаляет их; бакеты и данные не трогаются.

### Группы LDAP в токене (`groups`)

В realm объявлен client scope `groups` с маппером
`oidc-group-membership-mapper`, и он входит в `defaultDefaultClientScopes`.
Поэтому группы из каталога попадают в оба токена любого клиента realm
без явного запроса scope:

| claim | значение |
|---|---|
| `groups` | `["platform-admin"]` (имя без слеша, `full.path=false`) |
| `email` | `platform-admin@<domain>` |
| `name` | `Platform Admin` |
| `preferred_username` | `platform-admin` |
| `given_name` / `family_name` | `Platform` / `Admin` |
| `sub` | `f:<provider-id>:platform-admin` |

Проверка (нужен клиент с `direct access grants`):

```bash
curl -s -X POST http://localhost:8080/realms/platform/protocol/openid-connect/token \
  -d client_id=<client> -d grant_type=password \
  -d username=platform-admin -d password=platform-admin \
  -d scope="openid email profile groups" \
  | jq -r '.access_token' | cut -d. -f2 | tr '_-' '/+' \
  | base64 -d 2>/dev/null | jq '.groups'
# ["platform-admin"]
```

Ограничения:

- **`clientScopes` в realm JSON отключает создание встроенных scopes.**
  Если объявить в JSON хотя бы один scope, Keycloak не создаст `profile`,
  `email`, `roles` и остальные автоматически — их нужно описать явно
  (они перечислены в `platform-realm.json`). Без этого из токена пропадут
  `email`, `name`, `preferred_username` и `realm_access`.
- **Формат групп** задаётся `full.path`: `false` → `<tenant>-member`,
  `true` → `/<tenant>-member`. Сейчас используется `false`.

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
- **Старые демо-учётки не удаляются автоматически**: на стендах, развёрнутых
  до 0.20.0, пользователи и группы `tenant*`/`tenant2*` остаются в каталоге,
  потому что LDIF повторно не выполняется. Удалите их вручную (phpLDAPadmin
  или `ldapdelete`) либо пересоздайте PVC `data-openldap-0`.
- **Демо-пароль**: у встроенной учётки `platform-admin` пароль равен логину.
  Для чего-то, кроме демонстрации, задайте пароль в LDIF либо замените
  `userPassword` через phpLDAPadmin.
- **Мапперы объявлены явно**: при импорте realm Keycloak не создаёт
  дефолтные LDAP-мапперы, без них федерация падает с
  `User returned from LDAP has null username`.
- **`givenName`/`sn`/`mail`** маппятся в `firstName`/`lastName`/`email`.
  Если в каталоге нет `mail`, email в Keycloak будет пустым.

Данные таблиц пишутся в `s3://lakehouse/warehouse` (бакет создаёт
post-install hook SeaweedFS).
