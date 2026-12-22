# argocd-tenant

Umbrella-чарт (app-of-apps) для **ArgoCD**: разворачивает в namespace тенанта
**JupyterHub** (интерактивные ноутбуки), **OIDC-gateway** (`oauth2-proxy`)
для демо-сервиса и будущих tenant-приложений, опционально **StarRocks**
(SQL-движок по Iceberg/данным тенанта) и опционально **CloudBeaver CE**
(веб-SQL-клиент за forward-auth).

JupyterHub ходит в Keycloak (core) **напрямую** через
`GenericOAuthenticator` — oauth2-proxy его не проксирует. oauth2-proxy
закрывает forward-auth'ом демо-сервис `<name>-gateway-demo`; тот же механизм
можно использовать для других Ingress'ов тенанта.

Чарт можно развернуть **несколько раз одновременно** в одном кластере:
`common.name` — это namespace, имя AppProject, префикс Application/release/
ресурсов, ClusterIP-DNS и публичных хостов `<name>-jupyter.<domain>` /
`<name>-demo.<domain>`. Второй экземпляр — это второй root-Application с другим
`common.name` (в т.ч. из другой ветки git, см. раздел «Несколько экземпляров»).

Values дочерних чартов лежат в **отдельных файлах** и повторяют структуру
default `values.yaml` этих чартов. В общем `values.yaml` остались только
значения, влияющие на работу приложений (`common.*`) и оверлеи.
Всё, что управляет развёртыванием (источник, версия, releaseName,
`syncPolicy`), задано в манифестах `templates/*-app.yaml`.

| Приложение | Источник | Версия | Values | Где задан источник |
|---|---|---|---|---|
| `jupyterhub` | `https://hub.jupyter.org/helm-chart` (chart `jupyterhub`) | `4.3.5` | `values/jupyterhub.yaml` | `templates/jupyterhub-app.yaml` |
| `oauth2-proxy` | `https://oauth2-proxy.github.io/manifests` (chart `oauth2-proxy`) | `10.7.4` | `values/oauth2-proxy.yaml` | `templates/oauth2-proxy-app.yaml` |
| `starrocks` | `https://starrocks.github.io/starrocks-kubernetes-operator` (chart `starrocks`) | `1.11.8` | `values/starrocks.yaml` | `templates/starrocks-app.yaml` |
| `cloudbeaver` | `https://avistotelecom.github.io/charts/` (chart `cloudbeaver`) | `1.1.8` | `values/cloudbeaver.yaml` | `templates/cloudbeaver-app.yaml` |

Что рендерит чарт:

- `Namespace` `<name>` (по умолчанию `tenant`);
- `AppProject` `<name>` (разрешённые источники и destination; `sourceRepos: "*"`);
- `Application <name>-jupyterhub` (sync-wave 1) с автоматическим синком
  (`prune`, `selfHeal`);
- `Application <name>-oauth2-proxy` (sync-wave 2, при
  `common.gateway.enabled: true`);
- `Application <name>-starrocks` (sync-wave 3, при
  `common.starrocks.enabled: true`) — `StarRocksCluster` в namespace тенанта;
  оператор StarRocks и CRD ставит core (`<core>-starrocks-operator`);
- `Application <name>-cloudbeaver` (sync-wave 3, при
  `common.cloudbeaver.enabled: true`) — CloudBeaver CE, namespace тенанта;
  публикуется через oauth2-proxy на `cloudbeaver.<name>-demo.<domain>`;
- `Secret <name>-starrocks-s3` (при `common.starrocks.mode: shared-data`) —
  создаёт `tenant-onboarding-manager` в core: технический IAM-пользователь
  `<name>-starrocks` + access key и параметры S3 для
  `scripts/init-starrocks-shared-data.sh`;
- `ServiceAccount <name>-spark`, `Role`/`RoleBinding` `<name>-spark-driver` —
  RBAC для Spark-on-K8s (`templates/spark-rbac.yaml`);
- демо-сервис `<name>-gateway-demo` (Deployment/Service/Ingress, sync-wave 3,
  при `common.demo.enabled` + `common.gateway.enabled`);
- опционально `Ingress <name>-jupyterhub` при `common.ingress.enabled: true`.

> StarRocks — opt-in: по умолчанию `common.starrocks.enabled: false`.
> Поддерживаются режимы `shared-nothing` (FE+BE) и `shared-data` (FE+CN +
> S3 SeaweedFS). Подробности — раздел «StarRocks» ниже.
>
> CloudBeaver — opt-in: по умолчанию `common.cloudbeaver.enabled: false`.
> Community Edition, вход внутри приложения локальный, снаружи закрыт
> forward-auth oauth2-proxy. Подробности — раздел «CloudBeaver» ниже.

## Структура

```
deploy/tenant/
  values.yaml                    # common.* + оверлеи (jupyterHub.values, gateway.values, starrocks.values)
  values/jupyterhub.yaml         # копия default values.yaml чарта jupyterhub 4.3.5
  values/oauth2-proxy.yaml       # копия default values.yaml чарта oauth2-proxy 10.7.4
  values/starrocks.yaml          # копия default values.yaml чарта starrocks 1.11.8
  values/cloudbeaver.yaml        # копия default values.yaml чарта cloudbeaver 1.1.8
  values.example.yaml            # шаблон оверлея инстанса (см. live/)
  scripts/
    sync-child-values.sh         # сверка values/<chart>.yaml с upstream
    gen-cookie-secret.sh         # cookie-secret для oauth2-proxy (32 байта base64url)
    keycloak-ensure-tenant-client.sh  # OIDC-клиент тенанта (JupyterHub + oauth2-proxy)
    init-starrocks-shared-data.sh     # storage volume для StarRocks shared-data
    sync-starrocks-ldap-users.sh      # ручное применение StarRocks LDAP sync SQL
  templates/
    _helpers.tpl                 # tenant.name/tenant.host/oidcIssuer + childValues
    jupyterhub-app.yaml          # Application: источник/версия/releaseName/syncPolicy
    oauth2-proxy-app.yaml        # Application OIDC-gateway тенанта
    starrocks-app.yaml           # Application StarRocks-кластера тенанта
    cloudbeaver-app.yaml         # Application CloudBeaver CE тенанта
    starrocks-root-password.yaml # Secret root-пароля StarRocks
    starrocks-ssl.yaml         # Secret JKS-keystore для TLS MySQL-протокола FE
    starrocks-hook-scripts.yaml  # ConfigMap скриптов PostSync hook'ов и CronJob'а
    starrocks-root-password-hook.yaml  # PostSync Job: установка root-пароля
    starrocks-shared-data-hook.yaml    # PostSync Job: init storage volume
    starrocks-ldap-policy.yaml         # ConfigMap roleGrants для LDAP-синхронизации
    starrocks-ldap-sync-hook.yaml      # PostSync Job: применение sync.sql
    starrocks-ldap-sync-cronjob.yaml   # CronJob: периодическое применение sync.sql
    demo/gateway-demo.yaml       # демо-сервис за forward-auth (raw-манифесты)
    project.yaml                 # AppProject
    namespace.yaml               # Namespace + аннотации tenant.platform/oidc-*
    oidc-client-secret.yaml      # Secret OIDC-клиента для onboarding-менеджера
    spark-rbac.yaml              # RBAC для Spark-on-K8s
```

## Общие переменные

Блок `common.*` в `values.yaml` — единый источник. В `values/jupyterhub.yaml`
и `values/oauth2-proxy.yaml` он подставляется на «родных» путях чартов (файлы
рендерятся через `tpl`):

| `common.*` | Куда попадает |
|---|---|
| `common.name` | Namespace, AppProject, префикс `Application`/`releaseName`, `fullnameOverride` дочерних чартов, Spark RBAC, публичные хосты |
| `common.domain` | домены публичных хостов `<name>-jupyter.<domain>` и `<name>-demo.<domain>` |
| `common.hosts.jupyterHost` / `demoHost` | явные override'ы публичных хостов |
| `common.ingress.enabled` | включить `Ingress` JupyterHub через ingress-nginx |
| `common.ingress.className` | `ingressClassName` (по умолчанию `nginx`) |
| `common.ingress.httpPort` | публичный порт ingress-nginx в redirect/auth-signin URL |
| `common.platformCore` | лейбл namespace и (по умолчанию) имя core для issuer Keycloak |
| `common.oidc.clientId` | clientId в Keycloak (пусто → `common.name`), общий для JupyterHub и oauth2-proxy |
| `common.oidc.clientSecret` | client secret того же клиента |
| `common.oidc.issuerUrl` | issuer Keycloak; пусто → из `platformCore` + `domain` + `ingress.httpPort` |
| `common.oidc.realm` | realm Keycloak (по умолчанию `platform`) |
| `common.oidc.allowedGroups` | `--allowed-group` oauth2-proxy и `allowed_groups` JupyterHub |
| `common.gateway.enabled` | Application `<name>-oauth2-proxy` и Ingress демо-сервиса |
| `common.gateway.cookieSecret` | `--cookie-secret` oauth2-proxy |
| `common.demo.enabled` / `image.*` | демо-сервис `<name>-gateway-demo` |
| `common.cloudbeaver.enabled` | включить Application `<name>-cloudbeaver` (opt-in) |
| `common.starrocks.enabled` | включить Application `<name>-starrocks` (opt-in) |
| `common.starrocks.mode` | `shared-nothing` (FE+BE) или `shared-data` (FE+CN + S3) |
| `common.starrocks.sharedData.s3.*` | endpoint/region/bucket/path S3 для shared-data (креды создаёт tenant-onboarding-manager) |
| `common.starrocks.iceberg.enabled` | создать сервисного клиента Keycloak и external catalog Iceberg REST в StarRocks |
| `common.starrocks.iceberg.clientSecret` | секрет сервисного клиента Keycloak (`<name>-starrocks`) |
| `common.starrocks.iceberg.groups` | группы claim `groups` сервисного клиента (по умолчанию `[<name>-member]`) |
| `common.starrocks.ldap.enabled` | включить LDAP-аутентификацию StarRocks и синхронизацию пользователей/грантов |
| `common.starrocks.ldap.serverHost` / `serverPort` / `baseDn` / `bindDnPattern` | параметры LDAP (host вычисляется из `platformCore`, DN-паттерн — из `baseDn`) |
| `common.starrocks.ldap.roleGrants` | гранты StarRocks для ролей `admin`/`member`/`consumer` из LDAP-групп |
| `common.starrocks.ssl.enabled` | TLS MySQL-протокола FE (JKS-keystore в Secret `<name>-starrocks-ssl`) |
| `common.starrocks.ldap.syncSchedule` | расписание CronJob синхронизации (по умолчанию раз в минуту) |
| `common.storageClass` | `singleuser.storage.dynamic.storageClass` (пусто → `null`, т.е. дефолтная) |
| `common.imagePullSecret` | top-level `imagePullSecrets` (пусто → `[]`) |
| `common.jupyterhub.proxySecretToken` | `proxy.secretToken` (обязателен) |
| `common.jupyterhub.oauth.enabled` | прямой OAuth JupyterHub в Keycloak (`generic-oauth`) |
| `common.jupyterhub.oauth.adminGroups` | группы realm с admin в JupyterHub |

Оверлеи конкретных инстансов лежат вне чарта — `live/<cluster>/<name>/values.local.yaml`
(папка = `common.name`, см. `live/README.md`); dev-стенд коммитится в git.
Секреты (`proxySecretToken`, `oidc.clientSecret`, `gateway.cookieSecret`)
задаются там же. `proxySecretToken` обязателен: без него чарт генерирует новый
`randAlphaNum 64` при каждом рендере, и ArgoCD вечно показывает OutOfSync.
У каждого экземпляра должен быть свой токен.

Остальные настройки jupyterhub (образ, `defaultUrl`, `hub.config`,
`networkPolicy`, ресурсы, ingress…) задаются в `values/jupyterhub.yaml` на
путях самого чарта, oauth2-proxy — в `values/oauth2-proxy.yaml`. Места,
отличающиеся от upstream, помечены комментарием `LOCAL:`. Разовые/секретные
правки — оверлеи `jupyterHub.values` / `gateway.values` в
`live/<cluster>/<name>/values.local.yaml`.

## Именование экземпляра

`common.name` должен быть DNS-label ([a-z0-9-], начинается с буквы) длиной
до 24 символов. Из него получаются:

| Сущность | Имя |
|---|---|
| Namespace | `<name>` |
| AppProject | `<name>` |
| Application | `<name>-jupyterhub`, `<name>-oauth2-proxy`, `<name>-starrocks`, `<name>-cloudbeaver` |
| Helm release | `<name>-jupyterhub`, `<name>-oauth2-proxy`, `<name>-starrocks`, `<name>-cloudbeaver` |
| Hub Deployment/Service | `<name>-jupyterhub-hub` |
| Proxy Service | `<name>-jupyterhub-proxy-public` |
| user-scheduler ClusterRole/CRB | `<name>-jupyterhub-user-scheduler` |
| Spark ServiceAccount | `<name>-spark` |
| Spark Role/RoleBinding | `<name>-spark-driver` |
| OIDC-gateway | `<name>-oauth2-proxy` |
| StarRocks cluster | `<name>-starrocks` (FE `<name>-starrocks-fe-0`, BE/CN `<name>-starrocks-{be,cn}-0`) |
| CloudBeaver Deployment/Service/PVC/Ingress | `<name>-cloudbeaver` |
| Демо-сервис | `<name>-gateway-demo` |
| Публичный хост JupyterHub | `<name>-jupyter.<common.domain>` |
| Публичный хост demo/gateway | `<name>-demo.<common.domain>` |
| Публичный хост CloudBeaver | `cloudbeaver.<name>-demo.<common.domain>` |
| Внутренний DNS | `<name>-jupyterhub-proxy-public.<name>.svc.cluster.local` |

Важно: в `values/jupyterhub.yaml` `fullnameOverride` теперь равен
`<name>-jupyterhub`. Раньше там была пустая строка, которая для чарта
JupyterHub означает «без префикса»: ресурсы назывались `hub`, `proxy-public`,
`user-scheduler`. Cluster-scoped `user-scheduler` ClusterRole/CRB двух
экземпляров при этом конфликтовали бы.

## Онбординг в core

Подробная пошаговая процедура — [`onboarding.md`](onboarding.md).

Namespace получает лейбл `tenant.platform/tenant: "true"` — по нему
`tenant-onboarding-manager` в `core` создаёт LDAP-группы, S3-бакеты,
IAM-группы/policy, Iceberg namespaces и OIDC-клиента тенанта.

OIDC-клиент (один на JupyterHub и oauth2-proxy) создаётся автоматически:
tenant-чарт публикует желаемое состояние в аннотациях Namespace
(`tenant.platform/oidc-*`) и Secret `<name>-oidc-client`, а менеджер
идемпотентно синхронизирует его с Keycloak. Ручной скрипт
`scripts/keycloak-ensure-tenant-client.sh` оставлен как fallback.

Если в кластере несколько экземпляров `core`, задайте
`common.platformCore: core` (или имя своего экземпляра): namespace получит
лейбл `tenant.platform/core=<name>`, и менеджер этого core будет обрабатывать
только свои tenant'ы. Селектор настраивается в `deploy/core/values.yaml` →
`common.tenantOnboardingManager.additionalLabelSelector`.

Статус онбординга пишется в аннотации namespace
(`tenant.platform/onboarding-status`, `tenant.platform/onboarding-*`).

## Spark-on-Kubernetes: RBAC и сеть

Чтобы из ноутбука можно было запускать Spark в режиме `master=k8s://`
(драйвер в поде ноутбука, экзекьюторы — отдельные поды), чарт дополнительно
создаёт `templates/spark-rbac.yaml` (ServiceAccount `<name>-spark` +
Role/RoleBinding `<name>-spark-driver` в рамках namespace) и включает в
`values/jupyterhub.yaml`:

- `singleuser.serviceAccountName: <name>-spark` и
  `hub.config.KubeSpawner.automount_service_account_token: true`
  — иначе токен SA в под ноутбука не монтируется (kubespawner по умолчанию его
  не монтирует) и Spark не сможет создавать поды;
- `singleuser.extraEnv.K8S_NAMESPACE` / `SPARK_SA` / `IMAGE_PULL_SECRET`
  — примеры ноутбуков автоматически используют namespace, SA и imagePullSecret
  своего экземпляра.

### NetworkPolicy отключены

Сетевых ограничений в tenant нет — это осознанное решение для dev-кластера:

- `hub.networkPolicy.enabled`, `proxy.chp.networkPolicy.enabled`,
  `proxy.traefik.networkPolicy.enabled`, `singleuser.networkPolicy.enabled` —
  все `false`, поэтому чарт не создаёт ни одного объекта `NetworkPolicy`;
- `singleuser.cloudMetadata.blockWithIptables: false` — в поды ноутбуков не
  добавляется привилегированный initContainer, блокирующий
  `169.254.169.254:80` через iptables.

Следствия: ноутбуки (и все поды в namespace экземпляра) имеют неограниченный
входящий и исходящий трафик; сетевой изоляции между tenant-ами и от `core` /
`kube-system` нет. На bare-metal кластере cloud metadata server недоступен, но
**при переезде в облако это SSRF-риск** — тогда верните ограничения, выставив
`enabled: true` и описав нужные правила в `singleuser.networkPolicy.ingress`/
`egress`.

### PodDisruptionBudget отключены

Объектов группы `policy` в tenant тоже нет:

- `scheduling.userScheduler.pdb.enabled: false` — PDB у user-scheduler
  (`maxUnavailable: 1`) не создаётся;
- `scheduling.userPlaceholder.enabled: false` — отключает и
  `PodDisruptionBudget user-placeholder`, и сам `StatefulSet`
  (отдельного флага для PDB у чарта нет). Placeholder держал 0 реплик и нужен
  только cluster autoscaler'у, которого в кластере нет;
- `hub.pdb.enabled`, `proxy.chp.pdb.enabled` — `false` (upstream-дефолт).

Цена: при `kubectl drain` ноды оба пода `user-scheduler` могут эвакуироваться
одновременно — новые поды ноутбуков на это время будет планировать штатный
`kube-scheduler` (он остаётся доступен). Для dev-кластера это приемлемо.

Пример — `images/singleuser-pyspark-iceberg/examples/iceberg-rest-k8s.ipynb`.

## StarRocks

StarRocks разворачивается опционально (`common.starrocks.enabled: true`,
по умолчанию `false`). Требуется cluster-wide оператор StarRocks в core
(`common.starrocksOperator.enabled: true` ровно в одном экземпляре core:
он создаёт CRD `StarRocksCluster` и watches все namespace'ы). Tenant-чарт
создаёт только namespaced `StarRocksCluster` в своём namespace.

### Режимы

| `common.starrocks.mode` | Состав | Диск | Назначение |
|---|---|---|---|
| `shared-nothing` (по умолчанию) | FE + BE | FE meta PVC 10Gi, FE log 1Gi, BE data PVC 10Gi, BE log 1Gi | данные внутренних таблиц на локальном PVC BE |
| `shared-data` | FE + CN | FE meta PVC 10Gi, FE log 1Gi; CN cache/log — `emptyDir` | данные внутренних таблиц в S3 SeaweedFS, CN stateless |

Минимальные ресурсы для dev-стенда (заданы в `values/starrocks.yaml`):

- FE: requests `500m`/`1Gi`, limits `1`/`2Gi`, JVM heap `-Xmx1024m`;
- BE/CN: requests `500m`/`1Gi`, limits `1`/`2Gi`.

В `values/starrocks.yaml` имена всех ресурсов префиксуются `<name>-starrocks`;
`initPassword.enabled: false` (Job из чарта конфликтует с ArgoCD — пароль root
задаётся вручную/скриптом после старта).

### Включение

```yaml
common:
  starrocks:
    enabled: true
    mode: shared-nothing   # или shared-data
```

Для `shared-data` дополнительно задайте S3-доступ в
`live/<cluster>/<name>/values.local.yaml` (ключи с RW на `<bucket>/<path>/*`,
по умолчанию `<name>-private/starrocks`):

```yaml
common:
  starrocks:
    enabled: true
    mode: shared-data
    sharedData:
      s3:
        endpoint: ""          # пусто -> http://<platformCore>-seaweedfs-s3.<platformCore>.svc.cluster.local:8333
        region: us-east-1
        bucket: ""            # пусто -> <name>-private
        path: starrocks
```

S3 access/secret key в values не задаются: при `mode: shared-data`
`tenant-onboarding-manager` в core создаёт технического IAM-пользователя
`<name>-starrocks` (IAM-группа `<name>-member`) и Secret
`<name>-starrocks-s3` с ключами и параметрами S3. Hook
`<name>-starrocks-init-shared-data` ждёт появления Secret и ретраит
`CREATE STORAGE VOLUME` на случай задержки IAM.

Инициализация storage volume, установка root-пароля и LDAP-синхронизация
автоматизированы ArgoCD PostSync hook Job'ами в umbrella-чарте:

- `<name>-starrocks-root-password` (wave 5) — ждёт FE, идемпотентно
  устанавливает пароль root из Secret `<name>-starrocks-root-password`
  (`SET PASSWORD`), если root ещё без пароля / уже с нужным паролем;
- `<name>-starrocks-init-shared-data` (wave 6, только `shared-data`) — ждёт FE,
  идемпотентно создаёт `starrocks_shared` и делает его DEFAULT;
- `<name>-starrocks-init-iceberg-catalog` (wave 7, при
  `common.starrocks.iceberg.enabled`) — создаёт/обновляет external catalog
  `lakehouse` (Iceberg REST catalog core через APISIX/OPA);
- `<name>-starrocks-init-iceberg-catalog-ro` (wave 7, при
  `common.starrocks.iceberg.readOnly.enabled`) — создаёт/обновляет
  read-only каталог `lakehouse_public` для LDAP-роли `consumer`;
- `<name>-starrocks-ldap-sync` (wave 8, при `common.starrocks.ldap.enabled`) —
  применяет `sync.sql` из ConfigMap `<name>-starrocks-ldap-sync`.

Скрипты остаются ручным fallback'ом (например, для смены уже
установленного пароля или если hooks отключены/не выполнялись):

```bash
deploy/tenant/scripts/set-starrocks-root-password.sh <name>
# если на кластере уже был другой пароль:
# STARROCKS_CURRENT_PASSWORD='...' deploy/tenant/scripts/set-starrocks-root-password.sh <name>

deploy/tenant/scripts/init-starrocks-shared-data.sh <name>
# пароль root берётся из Secret <name>-starrocks-root-password;
# переопределить можно через STARROCKS_ROOT_PASSWORD='...'

deploy/tenant/scripts/sync-starrocks-ldap-users.sh <name>
# применяет sync.sql из ConfigMap <name>-starrocks-ldap-sync
```

Пароль root задаётся в `common.starrocks.rootPassword` (в
`live/<cluster>/<name>/values.local.yaml`). Tenant-чарт создаёт Secret
`<name>-starrocks-root-password`.

Проверка:

```bash
kubectl -n <name> get starrockscluster <name>-starrocks
kubectl -n <name> get pods | grep starrocks
kubectl -n <name> get pvc | grep starrocks
# shared-nothing:
# kubectl -n <name> exec <name>-starrocks-fe-0 -- mysql -h 127.0.0.1 -P 9030 -u root -e 'SHOW BACKENDS'
# shared-data (после init-скрипта):
# kubectl -n <name> exec <name>-starrocks-fe-0 -- mysql -h 127.0.0.1 -P 9030 -u root -e 'SHOW COMPUTE NODES; SHOW STORAGE VOLUMES'
```

Из ноутбука тенанта FE доступен по внутреннему DNS
`<name>-starrocks-fe-service.<name>.svc.cluster.local:9030` (точное имя
Service проверьте `kubectl -n <name> get svc | grep starrocks`). Наружу
MySQL-порт не публикуется; для внешнего доступа нужен отдельный
NodePort/LoadBalancer или TCP-прокси.

### LDAP-аутентификация и синхронизация пользователей

Включается в `live/<cluster>/<name>/values.local.yaml`:

```yaml
common:
  starrocks:
    enabled: true
    ldap:
      enabled: true
      baseDn: dc=platform,dc=local
      # serverHost по умолчанию:
      # <platformCore>-openldap.<platformCore>.svc.cluster.local
      # roleGrants можно переопределить под конкретные базы/каталоги:
      # roleGrants:
      #   admin: ["ALL ON ALL DATABASES"]
      #   member: ["SELECT ON ALL TABLES IN ALL DATABASES"]
      #   consumer: ["SELECT ON ALL TABLES IN ALL DATABASES"]
```

Что происходит:

1. FE StarRocks получает `authentication_ldap_simple_server_host/port` к
   OpenLDAP core (без пароля admin в tenant-конфиге). DN пользователя
   `uid=<uid>,ou=users,<baseDn>` передаётся в `CREATE/ALTER USER ... AS '<dn>'`
   из политики тенанта — в `fe.conf` его класть нельзя, потому что StarRocks
   раскрывает `${...}` как переменные окружения.
2. Tenant-чарт публикует в namespace аннотации
   `tenant.platform/starrocks-ldap-enabled/-policy-name/-sync-name` и
   ConfigMap `<name>-starrocks-ldap-policy` с `roleGrants`.
3. `tenant-onboarding-manager` в core читает LDAP-группы
   `<name>-admin/-member/-consumer`, объединяет гранты ролей и пишет
   ConfigMap `<name>-starrocks-ldap-sync` с `sync.sql` и `state.json`.
   SQL декларативный и самодостаточный: создаёт/переводит пользователей на
   LDAP-аутентификацию, выдаёт нужные гранты, отзывает снятые и удаляет
   пользователей, ушедших из групп тенанта. Служебные
   `root`/`admin`/`platform-admin` не трогаются.
4. PostSync hook (wave 8) и CronJob `<name>-starrocks-ldap-sync-cron`
   применяют `sync.sql` к FE построчно через `mysql` с root-паролем из Secret
   `<name>-starrocks-root-password` (повторный `REVOKE` уже отсутствующего
   гранта считается успехом). Периодичность —
   `common.starrocks.ldap.syncSchedule` (по умолчанию раз в минуту).

Проверка:

```bash
kubectl -n <name> get configmap <name>-starrocks-ldap-sync -o yaml
kubectl -n <name> get cronjob <name>-starrocks-ldap-sync-cron
kubectl -n <name> exec <name>-starrocks-fe-0 -- \
  mysql -h 127.0.0.1 -P 9030 -u root -p -e 'SHOW USERS'
# вход LDAP-пользователем (пароль — его LDAP-пароль):
kubectl -n <name> exec -it <name>-starrocks-fe-0 -- \
  mysql -h 127.0.0.1 -P 9030 -u <uid> -p \
  --default-auth mysql_clear_password --enable-cleartext-plugin
```

Пользователь StarRocks создаётся по `uid` из LDAP; для входа клиент должен
передавать пароль в clear-text (`mysql_clear_password`). Группы LDAP сами
по себе не дают прав в StarRocks — права выдаются сгенерированными `GRANT`
по ролям `admin`/`member`/`consumer`.

### TLS для JDBC/CloudBeaver и LDAP

JDBC-коннекторы (StarRocks Connector/J в CloudBeaver, MySQL Connector/J,
MariaDB Connector/J) отказываются выполнять плагин `mysql_clear_password`
без SSL:

```
SSL connection required for plugin "mysql_clear_password".
Check if 'sslMode' is enabled.
```

Поэтому для LDAP-пользователей из CloudBeaver нужно включить TLS на
MySQL-протоколе FE:

```yaml
common:
  starrocks:
    ssl:
      enabled: true
      keystorePassword: <пароль keystore>
      keyPassword: <пароль ключа>
      keystoreBase64: <base64 JKS-файла>
```

JKS-keystore генерируется, например, в поде FE (есть `keytool`):

```bash
PW='<пароль>'
kubectl -n <name> exec <name>-starrocks-fe-0 -- \
  keytool -genkeypair -alias starrocks -keyalg RSA -keysize 2048 -validity 3650 \
    -dname "CN=<name>-starrocks-fe-service.<name>.svc.cluster.local" \
    -keystore /tmp/starrocks-keystore.jks -storetype JKS \
    -storepass "$PW" -keypass "$PW"
kubectl -n <name> exec <name>-starrocks-fe-0 -- base64 -w0 /tmp/starrocks-keystore.jks
```

Tenant-чарт создаёт Secret `<name>-starrocks-ssl`, монтирует `keystore.jks` в
`/etc/starrocks/fe/ssl` и передаёт пароли в FE через env
(`STARROCKS_SSL_KEYSTORE_PASSWORD`/`STARROCKS_SSL_KEY_PASSWORD`); в `fe.conf`
прописываются `ssl_keystore_*` и `ssl_key_password`. Сертификат self-signed,
поэтому в настройках подключения CloudBeaver/StarRocks Connector/J добавьте
driver property:

```
sslMode=REQUIRED
```

(или `useSSL=true;verifyServerCertificate=false` для старых JDBC-драйверов).
`ssl_force_secure_transport` не включается — хуки и root-подключения без SSL
продолжают работать.

### Iceberg REST catalog core

При `common.starrocks.iceberg.enabled: true` tenant-чарт автоматизирует
доступ к Iceberg-таблицам Spark через REST-каталог `core`:

```yaml
common:
  starrocks:
    iceberg:
      enabled: true
      catalogName: lakehouse
      clientId: ""              # пусто -> <name>-starrocks
      clientSecret: <openssl rand -hex 32>
      groups:
        - <name>-member         # RW в private и public
      readOnly:
        enabled: true
        catalogName: lakehouse_public
        clientId: ""            # пусто -> <name>-starrocks-consumer
        clientSecret: <openssl rand -hex 32>
        groups:
          - <name>-consumer     # только чтение <name>-public
      # s3.* пусто (mode=shared-data) -> технический S3-пользователь StarRocks
```

Что создаётся:

- основной Secret `<name>-starrocks-iceberg` и read-only Secret
  `<name>-starrocks-iceberg-ro` (`client-id`, `client-secret`,
  `s3-endpoint`, `s3-region`, `s3-access-key`, `s3-secret-key`,
  `s3-enable-ssl`);
- для LDAP-роли `consumer` шаблон политики StarRocks заменяет
  `USAGE ON ALL CATALOGS` на `USAGE ON CATALOG lakehouse_public`, поэтому
  `consumer` не получает доступ к member-каталогу `lakehouse`, а OPA для
  сервисного клиента `*-starrocks-consumer` разрешает только чтение
  `<name>-public`;
- аннотации Namespace `tenant.platform/starrocks-iceberg-*` — по ним
  `tenant-onboarding-manager` в core идемпотентно создаёт/обновляет
  confidential-клиента Keycloak `<name>-starrocks` с `serviceAccountsEnabled`,
  `aud=iceberg` и hardcoded claim `groups`;
- PostSync hook `<name>-starrocks-init-iceberg-catalog` (wave 7), который
  получает OAuth2-токен через `client_credentials` и выполняет
  `CREATE EXTERNAL CATALOG lakehouse ...` / `ALTER CATALOG ... SET PROPERTIES`;
- PostSync hook `<name>-starrocks-init-iceberg-catalog-ro` (wave 7) — то же
  для read-only каталога `lakehouse_public` с клиентом
  `<name>-starrocks-consumer`;
- для внешнего каталога гранты в `sync.sql` выполняются в контексте каталога:
  `IN CATALOG lakehouse ...` / `IN CATALOG lakehouse_public ...`
  превращается в `SET CATALOG <catalog>; GRANT ...` в одной MySQL-сессии.

Пример запроса из StarRocks (имена с дефисом квотируйте):

```sql
SHOW CATALOGS;
SET CATALOG lakehouse;
SHOW DATABASES;
SELECT * FROM lakehouse.`<name>-public`.orders LIMIT 10;

-- read-only каталог для пользователей с LDAP-группой <name>-consumer:
SET CATALOG lakehouse_public;
SELECT * FROM lakehouse_public.`<name>-public`.orders LIMIT 10;
```

Особенности:

- `catalog.access.control=allowall` не включается: доступ пользователей
  внутри тенанта разграничивают роли StarRocks (`roleGrants`), а OPA проверяет
  группы сервисного клиента;
- Spark-таблицы должны лежать в бакетах тенанта (`<name>-private` /
  `<name>-public`, явный `LOCATION` в `CREATE TABLE`); текущий `JdbcCatalog`
  без `LOCATION` кладёт таблицы в общий `s3://lakehouse/warehouse`, куда у
  тенантного S3-ключа нет доступа;
- `vended-credentials-enabled=false`: S3-креды передаются в StarRocks
  явно; `include-credentials` у метастора включать нельзя;
- OPA запрещает `rename` и `transactions/commit` — чтение таблиц Spark
  работает, запись/DDL из StarRocks проверяйте отдельно.

Пример работы с StarRocks из ноутбука (CREATE TABLE / INSERT / SELECT) —
`images/singleuser-pyspark-iceberg/examples/starrocks-crud.ipynb`.

## CloudBeaver

CloudBeaver — веб-SQL-клиент (Community Edition, образ
`dbeaver/cloudbeaver`). Разворачивается опционально
(`common.cloudbeaver.enabled: true`, по умолчанию `false`), один PVC
`<name>-cloudbeaver` (5Gi) с H2-базой и workspace в
`/opt/cloudbeaver/workspace`.

### Включение

```yaml
common:
  cloudbeaver:
    enabled: true
```

Для публикации нужны одновременно `common.ingress.enabled: true` и
`common.gateway.enabled: true`. Без них CloudBeaver разворачивается только как
ClusterIP без Ingress.

Публичный адрес по умолчанию:

```
http://cloudbeaver.<name>-demo.<common.domain>:<ingress.httpPort>/
```

Хост вычисляется helper'ом `tenant.cloudbeaverHost` как поддомен demo-хоста
(override — `common.hosts.cloudbeaverHost`, он тоже должен быть поддоменом
demo-хоста). Поддомен нужен, чтобы браузер отправлял общую cookie
`oauth2-proxy` (`--cookie-domain=.<name>-demo.<domain>`) и на demo-хост (где
происходит OIDC-callback), и на CloudBeaver.

### Аутентификация и ограничения

- Доступ снаружи закрыт forward-auth'ом существующего `oauth2-proxy` тенанта
  (те же `common.oidc.allowedGroups`, что и у demo).
- Внутри CloudBeaver CE вход **локальный**: Community Edition не поддерживает
  OIDC/Keycloak, а reverse-proxy header auth не включён (требует отдельной
  защиты от подмены заголовков и настройки `.cloudbeaver.runtime.conf`).
- `values/cloudbeaver.yaml` задаёт `CB_SERVER_URL` и
  `CLOUDBEAVER_FORCE_HTTPS=false` для HTTP-стенда без TLS, а также
  forward-auth-аннотации и таймауты ingress под WebSocket `/api/ws`.
- Пользователи, подключения и сохранённые credentials живут в PVC
  `<name>-cloudbeaver`. При удалении namespace/PVC данные теряются.
- Первый вход выполняется учётной записью администратора CloudBeaver; пароль
  администратора нужно сменить сразу после установки.

Проверка:

```bash
kubectl -n <name> get deploy,svc,pvc,ingress | grep cloudbeaver
kubectl -n <name> logs deploy/<name>-cloudbeaver --tail=50
curl -sI http://cloudbeaver.<name>-demo.<common.domain>:30080/
# без сессии — редирект на Keycloak; после входа —
# редирект обратно на cloudbeaver.<name>-demo.<domain>
```

## Предпосылки

1. **ArgoCD** установлен в кластере.
2. В ArgoCD зарегистрированы публичные helm-репозитории JupyterHub,
   oauth2-proxy, StarRocks и CloudBeaver (для ArgoCD CLI в Docker — см.
   `deploy/core/DEPLOYMENT.md`):
   ```bash
   argocd repo add https://hub.jupyter.org/helm-chart --type helm --name jupyterhub
   argocd repo add https://oauth2-proxy.github.io/manifests --type helm --name oauth2-proxy
   argocd repo add https://starrocks.github.io/starrocks-kubernetes-operator --type helm --name starrocks
   argocd repo add https://avistotelecom.github.io/charts/ --type helm --name cloudbeaver
   ```
3. **core развёрнут**: Keycloak доступен как issuer, а в realm `platform`
   создан OIDC-клиент тенанта (см. `scripts/keycloak-ensure-tenant-client.sh`).
   Для issuer по умолчанию задайте `common.platformCore: core`; для настоящего
   DNS/TLS — `common.oidc.issuerUrl`.
4. **(Только для приватного зеркала)** в namespace экземпляра создан
   imagePullSecret; имя задаётся через `common.imagePullSecret` (по умолчанию
   пусто — образы публичные). Пример:
   ```bash
   kubectl -n <name> create secret docker-registry regcred \
     --docker-server=ghcr.io --docker-username=<login> --docker-password=<PAT>
   ```

   > Если секрет нужен, создайте его **до первого синка**: шаблон
   > `imagePullSecrets` ссылается на секрет по имени, но не создаёт его. Без
   > него hook `hook-image-puller` (sync-wave -5) не скачает singleuser-образ,
   > упадёт в `Init:ImagePullBackOff`, и `Application <name>-jupyterhub`
   > останется `OutOfSync/Missing` с сообщением
   > `waiting for completion of hook apps/DaemonSet/<name>-jupyterhub-hook-image-puller`.
   > Лечение постфактум: создать секрет и удалить поды-puller
   > (`kubectl -n <name> delete pod -l component=image-puller`), ArgoCD сам
   > повторит hook.

5. Для публикации JupyterHub/demo/CloudBeaver снаружи — установленный
   `ingress-nginx` и `common.domain` (или `common.hosts.jupyterHost` /
   `demoHost` / `cloudbeaverHost`).
6. Для StarRocks — cluster-wide оператор StarRocks в core
   (`common.starrocksOperator.enabled: true` в одном экземпляре core).

## Установка

```bash
# 1. Оверлей инстанса (папка = common.name; dev-стенд коммитится в git)
cp deploy/tenant/values.example.yaml live/cluster1/tenant/values.local.yaml
$EDITOR live/cluster1/tenant/values.local.yaml  # common.name/domain/platformCore,
                                      # oidc.clientSecret, gateway.cookieSecret,
                                      # proxySecretToken, common.cloudbeaver.enabled

# 2. Проверка
helm lint deploy/tenant
helm template deploy/tenant -f live/cluster1/tenant/values.local.yaml

# 3. Применить (создаст Namespace, AppProject, Application'ы jupyterhub,
#    oauth2-proxy, starrocks при common.starrocks.enabled, cloudbeaver при
#    common.cloudbeaver.enabled, демо-сервис при включённых common.demo/gateway)
helm template deploy/tenant -f live/cluster1/tenant/values.local.yaml | kubectl apply -f -
```

Публичные URL при включённых ingress/gateway:

```
http://<name>-jupyter.<common.domain>:30080/
http://<name>-demo.<common.domain>:30080/      # demo за forward-auth
http://cloudbeaver.<name>-demo.<common.domain>:30080/  # CloudBeaver за forward-auth
```

Порт `30080` — NodePort 80 существующего ingress-nginx (в других кластерах
может отличаться).

## Проверка после синка

```bash
kubectl -n <name> get pods
kubectl -n <name> get svc <name>-jupyterhub-proxy-public
kubectl -n <name> get sa <name>-spark
kubectl -n <name> get role,rolebinding <name>-spark-driver
kubectl get clusterrole,clusterrolebinding | grep <name>-jupyterhub-user-scheduler
kubectl -n <name> get ingress <name>-jupyterhub   # при ingress.enabled
# при common.gateway.enabled:
kubectl -n <name> get svc <name>-oauth2-proxy <name>-gateway-demo
kubectl -n <name> get ingress <name>-oauth2-proxy <name>-gateway-demo
# при common.starrocks.enabled:
kubectl -n <name> get starrockscluster,pods,svc,pvc | grep starrocks
# при common.cloudbeaver.enabled:
kubectl -n <name> get deploy,svc,pvc,ingress | grep cloudbeaver
argocd app list | grep <name>
```

Проверка URL:

```bash
# JupyterHub: должен увести на страницу логина Keycloak
curl -I http://<name>-jupyter.<common.domain>:30080/

# demo: без сессии — 302 на Keycloak
curl -si http://<name>-demo.<common.domain>:30080/ | head -5

# CloudBeaver (при common.cloudbeaver.enabled): без сессии — 302 на Keycloak
curl -si http://cloudbeaver.<name>-demo.<common.domain>:30080/ | head -5
```

Полный сценарий входа (cookie oauth2-proxy и заголовки `X-Auth-Request-*`)
удобнее проходить в браузере: откройте demo-URL, войдите пользователем из
группы тенанта, после возврата сервис покажет заголовки запроса.

## OIDC-gateway и JupyterHub

В тенанте два независимых механизма аутентификации, оба через Keycloak (core):

```
JupyterHub (GenericOAuthenticator) ──OIDC──► Keycloak (core)
       ▲
       │ браузер
http://<name>-jupyter.<domain>/

demo / будущие tenant-сервисы
       ▲
       │ ingress-nginx forward-auth
       ├─ /oauth2/* ──► <name>-oauth2-proxy ──OIDC──► Keycloak (core)
       └─ /         ──► <name>-gateway-demo
http://<name>-demo.<domain>/
```

- **JupyterHub** ходит в Keycloak напрямую: `hub.config.JupyterHub.authenticator_class:
  generic-oauth`, redirect URI `<name>-jupyter.<domain>:<httpPort>/hub/oauth_callback`.
  oauth2-proxy его не проксирует (нет двойного входа).
- **oauth2-proxy** (`provider=oidc`, upstream `file:///dev/null`) закрывает
  forward-auth'ом demo-сервис и любые будущие Ingress'ы тенанта. Свой Ingress
  публикует `/oauth2/*` на `<name>-demo.<domain>`; демо-сервис — на том же
  хосте.
- **Один OIDC-клиент на tenant** (`common.oidc.clientId`, по умолчанию
  `common.name`) с двумя redirect URI. Секрет — общий
  (`common.oidc.clientSecret`).
- **Issuer** Keycloak: `common.oidc.issuerUrl` либо (если пусто) вычисляется из
  `common.platformCore` + `common.domain` + `common.ingress.httpPort` +
  `common.oidc.realm` (см. `tenant.oidcIssuer`). Он должен совпадать с issuer,
  который публикует Keycloak, и резолвиться из подов и из браузера.
- **Группы**: `common.oidc.allowedGroups` ограничивает вход (пусто — все
  аутентифицированные пользователи realm). Для admin в JupyterHub задайте
  `common.jupyterhub.oauth.adminGroups` (например `<tenant>-admin`).

Создание/обновление клиента выполняется автоматически
`tenant-onboarding-manager` в core: tenant-чарт публикует в аннотациях
Namespace `tenant.platform/oidc-*` (enabled/client-id/redirect-uris/secret-name),
а в namespace создаётся Secret `<name>-oidc-client` с `client-secret`. Менеджер
сверяет клиента при каждом запуске CronJob, в том числе у уже готового tenant'а.

Ручной скрипт остаётся аварийным fallback'ом:

```bash
KEYCLOAK_URL='http://<core>-keycloak.<domain>:30080' \
REALM=platform \
ADMIN_PASSWORD='<common.keycloak.adminPassword>' \
CLIENT_ID='<name>' \
CLIENT_SECRET='<common.oidc.clientSecret>' \
REDIRECT_URIS='http://<name>-jupyter.<domain>:30080/hub/oauth_callback,http://<name>-demo.<domain>:30080/oauth2/callback' \
  deploy/tenant/scripts/keycloak-ensure-tenant-client.sh
```

Cookie-secret для oauth2-proxy:

```bash
deploy/tenant/scripts/gen-cookie-secret.sh
```

Ограничения dev-стенда (как и раньше в core):

- **Нет TLS.** `--cookie-secure=false`, трафик и `clientSecret` идут по HTTP.
  Для реального использования — TLS на ingress, `cookie-secure=true` и
  `https`-redirect URI в клиенте.
- **LDAP-пользователи с `email_verified=false`.** oauth2-proxy запускается с
  `--insecure-oidc-allow-unverified-email=true` и JupyterHub не проверяет
  `email_verified`; адрес считается доверенным, потому что приходит из
  каталога.
- **auth-url — внутренний Service.** `auth-url` указывает на
  `<name>-oauth2-proxy.<name>.svc.cluster.local` (порт 80 на IP ноды не
  слушается), `auth-signin` — публичный адрес с `ingress.httpPort`.
- **Cookie привязана к demo-хосту.** Сервисы за gateway публикуются на
  demo-хосте или его поддоменах (`cloudbeaver.<name>-demo.<domain>`) с общей
  cookie-domain `.<name>-demo.<domain>`. Для сервиса на другом (sibling) хосте
  понадобится отдельный auth-proxy или cookie-domain на общий родительский
  домен.

## Несколько экземпляров

Каждый экземпляр — отдельный root-Application со своим `common.name` и своей
папкой `live/<cluster>/<name>/values.local.yaml`:

```
root app tenant-umbrella  (revision master)   -> common.name=tenant  -> ns tenant
root app tenant2-umbrella (revision feat/x)   -> common.name=tenant2 -> ns tenant2
```

Имена `common.name` должны быть уникальны в кластере: это namespace, имя
AppProject и префикс cluster-scoped ресурсов. Root-приложения могут брать чарт
из разных веток git; ветка должна содержать уже переработанный чарт (с
`common.name`), иначе она отрендерит старые жёсткие имена и столкнётся с
первым экземпляром.

```bash
mkdir live/cluster2/tenant2
cp live/cluster1/tenant/values.local.yaml live/cluster2/tenant2/values.local.yaml
$EDITOR live/cluster2/tenant2/values.local.yaml   # common.name: tenant2 (+ свои секреты)

argocd app create tenant2-umbrella \
  --repo https://github.com/kmor76/platform.git \
  --path deploy/tenant \
  --revision feat/my-branch \
  --project default \
  --dest-server https://kubernetes.default.svc \
  --dest-namespace argocd \
  --sync-policy automated --auto-prune --self-heal \
  --set-finalizer \
  --values-literal-file /work/live/cluster2/tenant2/values.local.yaml
```

## Развёртывание через root-приложение (ArgoCD CLI в Docker)

Umbrella-чарт можно «подключить» к ArgoCD как **root-приложение (app-of-apps)**:
ArgoCD сам применяет чарт из git и синкает дочерние приложения.

Используется Docker-вариант CLI из `deploy/core/DEPLOYMENT.md` (alias монтирует
корень репозитория как `/work`; запускайте из корня репо).

**1. Зарегистрировать источники в ArgoCD:**

```bash
# публичный helm-репозиторий JupyterHub
argocd repo add https://hub.jupyter.org/helm-chart --type helm --name jupyterhub
# публичный helm-репозиторий StarRocks (нужен при common.starrocks.enabled)
argocd repo add https://starrocks.github.io/starrocks-kubernetes-operator --type helm --name starrocks
# публичный helm-репозиторий CloudBeaver (нужен при common.cloudbeaver.enabled)
argocd repo add https://avistotelecom.github.io/charts/ --type helm --name cloudbeaver
# git-репозиторий, где лежит umbrella (публичный — креды не нужны)
argocd repo add https://github.com/kmor76/platform.git --name platform
```

**2. Создать root-приложение** (путь `deploy/tenant`, тип helm определяется
автоматически). Секреты (`live/<cluster>/<name>/values.local.yaml`) передаём через
`--values-literal-file`:

```bash
argocd app create tenant-umbrella \
  --repo https://github.com/kmor76/platform.git \
  --path deploy/tenant \
  --project default \
  --dest-server https://kubernetes.default.svc \
  --dest-namespace argocd \
  --revision master \
  --sync-policy automated --auto-prune --self-heal \
  --set-finalizer \
  --values-literal-file /work/live/cluster1/tenant/values.local.yaml
```

> Флаг `--type` в CLI v3.x не нужен — тип helm определяется автоматически.
> `--values-literal-file` кладёт весь `live/<cluster>/<name>/values.local.yaml` в
> `spec.source.helm.valuesObject` (секреты попадают в приложение). Альтернатива —
> `--helm-set common.jupyterhub.proxySecretToken=...`, если не хотите передавать
> весь файл.

**3. Sync и проверка:**

```bash
argocd app sync tenant-umbrella   # создаст Namespace, AppProject, Application <name>-jupyterhub
argocd app list | grep -E 'tenant|jupyter'
```

## Обновление версии jupyterhub

1. Поднимите версию в `templates/jupyterhub-app.yaml` (`targetRevision`).
2. Сверьте наш файл с upstream-дефолтами новой версии:
   ```bash
   deploy/tenant/scripts/sync-child-values.sh jupyterhub <version>
   ```
   Скрипт ничего не перезаписывает: он печатает diff «upstream defaults vs
   `values/jupyterhub.yaml`». Перенесите в `values/jupyterhub.yaml` значимые
   изменения, сохранив пометки `LOCAL:`.
3. **Выровняйте образ ноутбука**: singleuser-образ должен нести ТУ ЖЕ версию
   jupyterhub, что hub. После смены версии пересоберите
   `images/singleuser-pyspark-iceberg` и обновите `singleuser.image.tag` в
   `values/jupyterhub.yaml` (иначе «Redirect loop detected»).
4. `helm lint` + `helm template` → коммит → sync.

## Обновление версии oauth2-proxy

1. Поднимите `targetRevision` в `templates/oauth2-proxy-app.yaml`.
2. Сверьте `values/oauth2-proxy.yaml` с upstream:
   ```bash
   deploy/tenant/scripts/sync-child-values.sh oauth2-proxy <version>
   ```
   Перенесите значимые изменения, сохранив пометки `LOCAL:`.
3. `helm lint` + `helm template` → коммит → sync.

## Обновление версии StarRocks

1. Поднимите `targetRevision` в `templates/starrocks-app.yaml` и
   `deploy/core/templates/starrocks-operator-app.yaml` (версии чартов
   `starrocks` и `operator` должны совпадать).
2. Сверьте values с upstream:
   ```bash
   deploy/tenant/scripts/sync-child-values.sh starrocks <version>
   deploy/core/scripts/sync-child-values.sh starrocks-operator <version>
   ```
   Перенесите значимые изменения, сохранив пометки `LOCAL:`.
3. `helm lint` + `helm template` (оба режима) → коммит → sync.

## Обновление версии CloudBeaver

1. Поднимите `targetRevision` в `templates/cloudbeaver-app.yaml`.
2. Сверьте `values/cloudbeaver.yaml` с upstream:
   ```bash
   deploy/tenant/scripts/sync-child-values.sh cloudbeaver <version>
   ```
   Перенесите значимые изменения, сохранив пометки `LOCAL:`, и при
   необходимости обновите `image.tag`.
3. Проверьте, что в upstream `values.yaml` не появилось Helm-выражений `{{`
   в комментариях/значениях (файл рендерится через `tpl`).
4. `helm lint` + `helm template` → коммит → sync.

## Переход на 0.5.0 (multi-instance)

В 0.5.0 имена всех ресурсов получили префикс `common.name`, поэтому у
существующего экземпляра переименовываются release и объекты:
`jupyterhub` → `<name>-jupyterhub`, `hub` → `<name>-jupyterhub-hub`,
`proxy-public` → `<name>-jupyterhub-proxy-public`, `user-scheduler` →
`<name>-jupyterhub-user-scheduler`, `spark` → `<name>-spark` и т.д.
ArgoCD с `prune: true` удалит старые Application и создаст новые, а новые
PVC — новые. **Данные (hub sqlite и домашние каталоги пользователей) не
переносятся.**

Переход «с нуля» (сценарий для dev-стенда):

```bash
# 1. Удалить старый root-app и дождаться очистки namespace/apps
kubectl -n argocd delete app tenant-umbrella
kubectl get ns tenant          # должен исчезнуть

# 2. Обновить оверлей инстанса под новую схему:
#    common.namespace/common.project -> common.name (+ common.domain,
#    common.ingress.*). Файл — live/<cluster>/<name>/values.local.yaml.
$EDITOR live/cluster1/tenant/values.local.yaml

# 3. Пересоздать root-app на новой версии чарта (см. раздел выше)
argocd app create tenant-umbrella ... --revision master
```

Если данные нужно сохранить — это ручная операция: удалить дочерние
Application с `--cascade=orphan`, затем пересоздать StatefulSet'ы/Deployment
с существующими PVC (имена PVC содержат namespace, но не release, поэтому
они переживут переименование, пока namespace не удалён).

## Переход на 0.7.0 (OIDC-gateway из core)

В 0.7.0 `oauth2-proxy`, демо-сервис и OIDC-клиент `gateway` перенесены из
`deploy/core` в tenant. JupyterHub переведён с dummy-аутентификации на прямой
OAuth в Keycloak.

1. В `live/cluster1/core/values.local.yaml` удалите `common.gateway.*` и
   `common.demo.*`, добавьте `common.ingress.httpPort` и
   `common.keycloak.ingress.enabled: true` (см. `deploy/core/DEPLOYMENT.md`,
   «Переход на 0.23.0»).
2. В `live/<cluster>/<tenant>/values.local.yaml` добавьте `common.platformCore`,
   `common.ingress.httpPort`, `common.oidc.*`, `common.gateway.*`,
   `common.demo.*` и `common.jupyterhub.oauth.enabled: true`.
3. OIDC-клиент создаётся автоматически: после синка tenant-чарт публикует
   аннотации `tenant.platform/oidc-*` и Secret `<name>-oidc-client`, а
   `tenant-onboarding-manager` в core создаёт/обновляет клиента в Keycloak.
   Для ручного аварийного создания остаётся
   `scripts/keycloak-ensure-tenant-client.sh`.
4. Синкните tenant. ArgoCD создаст `<name>-oauth2-proxy` и демо-сервис;
   JupyterHub переключится на вход через Keycloak.
5. Обновите снимок root-приложения:
   ```bash
   argocd app set tenant-umbrella --values-literal-file /work/live/<cluster>/<tenant>/values.local.yaml
   ```

## Удаление экземпляра

Если root-приложение создано с `--set-finalizer` (см. выше), достаточно
удалить его — ArgoCD каскадно уберёт всё остальное:

```bash
kubectl -n argocd delete app <name>-umbrella
```

Остальные экземпляры (`tenant2-umbrella`, ...) это не затрагивает — у каждого
своё root-приложение и свой namespace. Проверка:

```bash
kubectl -n argocd get app
kubectl get ns
kubectl get pv            # PV экземпляра должны исчезнуть (reclaimPolicy: Delete)
```

Если root-приложение создавалось **без** `--set-finalizer`, каскада не будет:
удалятся только `Namespace`/`AppProject`/`Application`-объекты, а сами
приложения останутся `Synced`. Тогда удалите их явно — у дочерних Application
финализатор уже стоит в шаблоне:

```bash
kubectl -n argocd delete app <name>-jupyterhub <name>-oauth2-proxy
kubectl delete ns <name>
kubectl -n argocd delete appproject <name>
```

> **Внимание: PVC удаляются вместе с namespace, данные не восстановить.**
> Для сохранения данных сделайте бэкап или предварительно смените
> `persistentVolumeReclaimPolicy` на `Retain`.

## Устранение неполадок

- **`common.name` не проходит валидацию** — имя должно быть DNS-label
  ([a-z0-9-], начинается с буквы) длиной до 24 символов. Это имя namespace.
- **`common.domain ... is required when common.ingress.enabled=true`** —
  задайте `common.domain` или `common.hosts.jupyterHost` либо выключите
  `common.ingress.enabled`.
- **`resource ClusterRole is not permitted in project <name>`** — чарт
  jupyterhub создаёт cluster-scoped RBAC (user-scheduler); в
  `templates/project.yaml` уже разрешены `ClusterRole`/`ClusterRoleBinding`
  в `clusterResourceWhitelist`.
- **Два экземпляра конфликтуют на `user-scheduler`** — проверьте, что в
  `values/jupyterhub.yaml` не вернули `fullnameOverride: ""`; он должен быть
  `{{ include "tenant.prefixed" (list . "jupyterhub") }}`.
- **`additional properties 'auth' not allowed` / `'storageClass' not allowed`** —
  версии jupyterhub 4.4+ валидируют values по схеме: нет топ-левел `auth`
  (используйте `hub.config.JupyterHub.authenticator_class`) и `storageClass`
  кладётся в `singleuser.storage.dynamic.storageClass`. Чарт в этом репозитории
  уже соответствует схеме.
- **Зависшая операция sync** — если после правки AppProject операция продолжает
  показывать старую ошибку (retry), отмените её и запустите sync заново:
  ```bash
  argocd app terminate-op <name>-jupyterhub
  argocd app sync <name>-jupyterhub
  ```
- **`500 Internal Server Error` / «Redirect loop detected. Notebook has jupyterhub
  X, but the Hub expects Y»** — singleuser-образ должен содержать ТУ ЖЕ версию
  jupyterhub, что hub-образ. `k8s-hub:4.3.5` собирает jupyterhub 5.4.6;
  `singleuser-pyspark-iceberg:0.3.0` собран на базе
  `k8s-singleuser-sample:4.3.5` и совместим. При смене версии чарта
  пересоберите образ (см. раздел выше). Чтобы вернуть базовый notebook —
  выровняйте hub на совместимую версию и уберите override `singleuser.image`.
- **`OutOfSync` без видимых изменений** — проверьте, что
  `common.jupyterhub.proxySecretToken` задан: при пустом значении чарт
  генерирует новый токен при каждом рендере.
- **Ingress есть, но URL не открывается** — проверьте, что хост
  `<name>-jupyter.<domain>` резолвится, ingress-nginx слушает нужный NodePort
  (в этом кластере `30080`) и `kubectl -n <name> get ingress <name>-jupyterhub`
  имеет адрес/бэкенд `<name>-jupyterhub-proxy-public`.
- **`common.oidc.issuerUrl ... required` / пустой issuer** — задайте
  `common.platformCore` и `common.domain` (issuer вычисляется автоматически)
  либо `common.oidc.issuerUrl` явно. Адрес должен совпадать с issuer Keycloak
  и резолвиться из подов и из браузера.
- **JupyterHub: `Invalid parameter: redirect_uri`** — `redirectUris` клиента
  Keycloak не совпадает с `http://<name>-jupyter.<domain>:<httpPort>/hub/oauth_callback`.
  Проверьте аннотации Namespace `tenant.platform/oidc-*` и Secret
  `<name>-oidc-client`; менеджер синхронизирует клиента при следующем запуске
  (или запустите Job вручную). Аварийный вариант — `keycloak-ensure-tenant-client.sh`.
- **`oauth2-proxy` в `CrashLoopBackOff`, `unable to discover issuer`** —
  issuer Keycloak недоступен из пода или `httpPort` не совпадает с публичным
  портом ingress. Проверьте:
  `kubectl -n <name> logs deploy/<name>-oauth2-proxy --tail=50` и
  `kubectl -n <name> run -it --rm t --image=curlimages/curl -- curl -sI http://<core>-keycloak.<domain>:<httpPort>/realms/platform/.well-known/openid-configuration`.
- **demo отдаёт 500/502** — проверьте аннотацию `auth-url`: она должна
  указывать на `<name>-oauth2-proxy.<name>.svc.cluster.local/oauth2/auth`, а не
  на публичный хост. Также проверьте, что Ingress'ы и Service
  `<name>-oauth2-proxy` существуют.
- **`502 Bad Gateway` на `/oauth2/callback`, `upstream sent too big header`** —
  в `values/oauth2-proxy.yaml` уже заданы `proxy-buffer-size: 16k` и
  `proxy-buffers-number: 4`; проверьте их на живом Ingress.
- **demo показывает страницу входа по кругу** — cookie не сохраняется:
  `--cookie-secure=false` (HTTP-стенд) и браузер не блокирует cookie для
  `*.nip.io`. В логах oauth2-proxy видны `/oauth2/auth` без сессии.
- **`common.gateway.cookieSecret` невалиден** — oauth2-proxy принимает только
  16/24/32 байта (base64url без padding). Используйте
  `deploy/tenant/scripts/gen-cookie-secret.sh`, а не `openssl rand -base64 32`.
- **CloudBeaver показывает логин по кругу / не пускает после Keycloak** —
  проверьте, что хост CloudBeaver является поддоменом demo-хоста
  (`cloudbeaver.<name>-demo.<domain>`), в `oauth2-proxy` есть
  `--cookie-domain=.<name>-demo.<domain>`, а `auth-signin` указывает на demo-хост
  с `rd=http://cloudbeaver.<name>-demo.<domain>:<httpPort>$escaped_request_uri`.
- **CloudBeaver: WebSocket не подключается / запросы обрываются** —
  проверьте аннотации Ingress (`proxy-read-timeout`/`proxy-send-timeout`,
  `proxy-buffer-size`) и что ingress-nginx пропускает `Upgrade` до Service
  `<name>-cloudbeaver:8978`.

## Как добавить ещё один Helm-чарт в umbrella

Паттерн тот же, что в `deploy/core` (подробнее — `deploy/README.md`,
раздел «Как добавить ещё один Helm-чарт»):

1. Положите default `values.yaml` нового чарта в `values/<chart>.yaml`
   (структура — как у чарта), подставьте общие значения ссылками на
   `common.*`.
2. Добавьте секцию-оверлей в `values.yaml` (`<chart>: { values: {} }`).
3. Создайте `templates/<chart>-app.yaml` по образцу `jupyterhub-app.yaml`:
   `repoURL`/`chart`/`targetRevision` — константами, имя Application,
   `releaseName`, `project` и `destination.namespace` — через helpers
   `tenant.prefixed` / `tenant.name`; `values` — `include "argocd.childValues"`
   (обёртка — в `_helpers.tpl`).
4. В `values/<chart>.yaml` задайте
   `fullnameOverride: "{{ include "tenant.prefixed" (list . "<chart>") }}"`,
   иначе ресурсы нового чарта не получат префикс экземпляра.
5. `templates/project.yaml`: `sourceRepos` уже `"*"`; при необходимости
   разрешите cluster-ресурсы в `clusterResourceWhitelist`.
6. Добавьте чарт в `scripts/sync-child-values.sh` (ветка `case` с его
   репозиторием).

> Подсказка: для чартов с cluster-ресурсами (CRD/операторы) добавляйте их в
> `spec.clusterResourceWhitelist` проекта, как это сделано в
> `deploy/core/templates/project.yaml`.
