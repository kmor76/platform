# Онбординг нового тенанта

Пошаговая процедура подключения нового тенанта к lakehouse: namespace,
JupyterHub, LDAP-группы, S3-бакеты, IAM-группы/policy и Iceberg namespaces.

> В примерах ниже имя экземпляра core — `core` (namespace `core`, CronJob
> `core-tenant-onboarding-manager`). Если у вас `core2` или другое имя,
> замените `core`/`core-` на соответствующее значение.

## Что происходит

1. В Kubernetes создаётся namespace тенанта `<tenant>`.
2. Namespace получает лейбл `tenant.platform/tenant=true`.
3. CronJob `core-tenant-onboarding-manager` в namespace `core` находит
   namespace по этому лейблу и идемпотентно создаёт:
   - LDAP-группы `<tenant>-admin`, `<tenant>-member`, `<tenant>-consumer`;
   - S3-бакеты `<tenant>-private`, `<tenant>-public`;
   - IAM-группы `<tenant>-admin`, `<tenant>-member`, `<tenant>-consumer` и
     managed policy с теми же именами из шаблонов
     `deploy/core/files/s3-policies/`;
   - Iceberg namespaces `<tenant>-private`, `<tenant>-public` с `location`
     `s3://<tenant>-private` и `s3://<tenant>-public`.
4. `deploy/tenant` разворачивает в namespace JupyterHub (вход через Keycloak
   напрямую), Spark RBAC, OIDC-gateway (`oauth2-proxy`) и (опционально)
   демо-сервис, CloudBeaver CE и Ingress'ы.
5. `tenant-onboarding-manager` в Keycloak создаёт/обновляет OIDC-клиент
   тенанта — один на JupyterHub и oauth2-proxy (по аннотациям Namespace,
   см. шаг 1.1).

> **Важно:** tenant-менеджер создаёт только группы. Пользователей в LDAP и IAM
> заводит `user-onboarding-manager` из `PlatformUser` в git. IAM-группы
> SeaweedFS — это группы IAM-пользователей, а не LDAP; связь между ними
> поддерживает контроллер пользователей. Подробности — в разделе
> «Пользователи и членство».

## Требования к имени

`<tenant>` — одновременно имя namespace, префикс ресурсов и имя тенанта в
LDAP/S3/Iceberg. Поэтому:

- DNS-label: `[a-z0-9-]`, начинается и заканчивается буквой/цифрой;
- не более **24 символов** для `common.name` tenant-чарта (ограничение
  валидатора `tenant.name`);
- не более **55 символов** для ручного namespace, чтобы `<tenant>-private`
  влез в лимит S3 (63 символа);
- имя уникально в кластере;
- системные имена (`core`, `argocd`, `kube-*`, `default`, namespace самого
  менеджера) запрещены.

Примеры: `tenant3`, `sales`, `analytics-2`.

## Предпосылки

1. `core` развёрнут и здоров:
   ```bash
   kubectl -n core get cronjob core-tenant-onboarding-manager
   kubectl -n core get pods
   ```
2. В ArgoCD зарегистрированы репозиторий платформы и публичные Helm-репозитории
   JupyterHub, oauth2-proxy, `https://starrocks.github.io/starrocks-kubernetes-operator`
   (если нужен StarRocks) и `https://avistotelecom.github.io/charts/`
   (если нужен CloudBeaver).
   Для StarRocks также должен быть включён cluster-wide оператор в одном
   экземпляре core (`common.starrocksOperator.enabled: true`).
3. В namespace тенанта есть `imagePullSecret`, если образы приватные. Имя
   задаётся в `common.imagePullSecret` (обычно `regcred`).
4. Для публикации JupyterHub/demo/CloudBeaver снаружи установлен
   `ingress-nginx` и задан `common.domain` (или `common.hosts.jupyterHost` /
   `demoHost` / `cloudbeaverHost`).
5. Keycloak в core опубликован (`common.keycloak.ingress.enabled: true`) и
   доступен администратор realm для создания OIDC-клиента.

## Шаг 1. Подготовить values тенанта

Скопируйте пример:

```bash
mkdir -p live/<cluster>/<tenant>
cp deploy/tenant/values.example.yaml live/<cluster>/<tenant>/values.local.yaml
```

Папка `live/<cluster>/<tenant>/` — это инстанс (папка = `common.name`), см.
`live/README.md`.

Отредактируйте:

```yaml
common:
  # Имя тенанта: namespace + префикс Application/release/ресурсов + хосты.
  name: tenant3

  # Привязка к core: лейбл namespace и issuer Keycloak по умолчанию.
  platformCore: core

  # Домен публичных хостов <name>-jupyter.<domain> и <name>-demo.<domain>.
  domain: 89.169.130.142.nip.io

  # Публикация через ingress-nginx.
  ingress:
    enabled: true
    className: nginx
    httpPort: 30080

  # Secret для pull приватных образов. Создаётся заранее (шаг 2).
  imagePullSecret: regcred

  # Один OIDC-клиент тенанта в Keycloak (core): JupyterHub + oauth2-proxy.
  # Секрет сгенерируйте: openssl rand -hex 32.
  oidc:
    clientId: tenant3
    clientSecret: <случайный_hex>
    issuerUrl: ""              # пусто -> http://core-keycloak.<domain>:<httpPort>/realms/platform
    realm: platform
    allowedGroups:             # пусто — все пользователи realm
      - tenant3-member
      - tenant3-admin

  # OIDC-gateway тенанта (demo и будущие сервисы).
  gateway:
    enabled: true
    # deploy/tenant/scripts/gen-cookie-secret.sh
    cookieSecret: <32_байта_base64url>

  # Демо-сервис за forward-auth (можно выключить).
  demo:
    enabled: true
    image:
      repository: mendhak/http-https-echo
      tag: "43"

  # CloudBeaver CE за forward-auth (опционально; требует ingress+gateway).
  cloudbeaver:
    enabled: true

  jupyterhub:
    # Обязателен: иначе чарт генерирует новый токен при каждом рендере.
    # Сгенерируйте: openssl rand -hex 32
    proxySecretToken: <случайная_hex-строка>
    # Прямой OAuth JupyterHub в Keycloak.
    oauth:
      enabled: true
      scopes: ["openid", "profile", "email", "groups"]
      usernameClaim: preferred_username
      loginService: Keycloak
      adminGroups:
        - tenant3-admin
```

Остальные параметры JupyterHub — в `values/jupyterhub.yaml`; oauth2-proxy —
в `values/oauth2-proxy.yaml`. Разовые переопределения — в `jupyterHub.values` /
`gateway.values` файла тенанта.

### StarRocks (опционально)

По умолчанию выключен. Чтобы включить, добавьте в `live/<cluster>/<tenant>/values.local.yaml`:

```yaml
common:
  starrocks:
    enabled: true
    # shared-nothing (FE+BE) или shared-data (FE+CN + S3 SeaweedFS)
    mode: shared-nothing
```

Для `shared-data` также задайте `common.starrocks.sharedData.s3.*`
(endpoint/region/bucket/path/accessKey/secretKey; ключи — с RW на
`<bucket>/<path>/*`, по умолчанию `<tenant>-private/starrocks`). После синка
ArgoCD PostSync hook'и автоматически установят root-пароль (если задан
`common.starrocks.rootPassword`), создадут/сделают DEFAULT storage volume и
(при включённом LDAP) применят синхронизацию пользователей.
LDAP-аутентификация StarRocks включается так:

```yaml
common:
  starrocks:
    ldap:
      enabled: true
      baseDn: dc=platform,dc=local
```

`tenant-onboarding-manager` в core периодически формирует SQL по членству в
LDAP-группах `<tenant>-admin/-member/-consumer`, а PostSync hook и CronJob
тенанта применяют его к FE: создают LDAP-пользователей StarRocks, выдают
гранты по `common.starrocks.ldap.roleGrants` и удаляют пользователей, ушедших
из групп. Ручные скрипты остаются fallback'ом:

```bash
# только если hook не выполнялся / нужно сменить уже заданный пароль:
STARROCKS_CURRENT_PASSWORD='...' deploy/tenant/scripts/set-starrocks-root-password.sh <tenant>
deploy/tenant/scripts/init-starrocks-shared-data.sh <tenant>
deploy/tenant/scripts/sync-starrocks-ldap-users.sh <tenant>
```

Подробности и проверка — `deploy/tenant/README.md`, раздел «StarRocks».

### CloudBeaver (опционально)

По умолчанию выключен. Чтобы включить, добавьте в `live/<cluster>/<tenant>/values.local.yaml`:

```yaml
common:
  cloudbeaver:
    enabled: true
```

Нужны `common.ingress.enabled: true` и `common.gateway.enabled: true`.
CloudBeaver CE публикуется за forward-auth на
`http://cloudbeaver.<tenant>-demo.<common.domain>:<httpPort>/`; вход внутри
CloudBeaver локальный. Подробности — `deploy/tenant/README.md`, раздел
«CloudBeaver».

Проверка без кластера:

```bash
helm lint deploy/tenant -f live/<cluster>/<tenant>/values.local.yaml
helm template <tenant> deploy/tenant \
  -f live/<cluster>/<tenant>/values.local.yaml > /tmp/<tenant>.yaml
```

### Шаг 1.1. OIDC-клиент тенанта в Keycloak

Один клиент используется JupyterHub и oauth2-proxy. Создавать его вручную не
нужно: tenant-чарт публикует желаемое состояние в аннотациях Namespace
(`tenant.platform/oidc-*`) и Secret `<tenant>-oidc-client`, а
`tenant-onboarding-manager` в core идемпотентно создаёт/обновляет клиента
при следующем запуске CronJob (раз в минуту).

Проверить после синка tenant:

```bash
kubectl get ns <tenant> -o jsonpath='{range .metadata.annotations}{@}{"\n"}{end}' \
  | grep tenant.platform/oidc
kubectl -n <tenant> get secret <tenant>-oidc-client
kubectl get ns <tenant> -o jsonpath='{.metadata.annotations.tenant\.platform/onboarding-oidc}{"\n"}'
```

Ожидаемо: `tenant.platform/onboarding-oidc: ready`.

Если нужно создать клиента вручную (аварийный вариант, например менеджер
недоступен), остаётся скрипт:

```bash
KEYCLOAK_URL='http://core-keycloak.<domain>:30080' \
REALM=platform \
ADMIN_PASSWORD='<common.keycloak.adminPassword>' \
CLIENT_ID='<tenant>' \
CLIENT_SECRET='<common.oidc.clientSecret>' \
REDIRECT_URIS='http://<tenant>-jupyter.<domain>:30080/hub/oauth_callback,http://<tenant>-demo.<domain>:30080/oauth2/callback' \
  deploy/tenant/scripts/keycloak-ensure-tenant-client.sh
```

## Шаг 2. Создать namespace (и imagePullSecret при приватном зеркале)

Tenant-чарт создаёт namespace сам, но если образы тянутся из приватного
реестра, `regcred` должен существовать **до** первого запуска pod'ов JupyterHub.
Поэтому namespace и секрет удобнее создать заранее:

```bash
kubectl create namespace <tenant> \
  --dry-run=client -o yaml | kubectl apply -f -

# Только для приватного зеркала (образы платформы публичные в GHCR):
kubectl -n <tenant> create secret docker-registry regcred \
  --docker-server=ghcr.io \
  --docker-username=<login> \
  --docker-password=<PAT>
```

По умолчанию `common.imagePullSecret` пуст — секрет не нужен.

## Шаг 3. Развернуть tenant-чарт

### Вариант A. Через ArgoCD (рекомендуется)

```bash
argocd app create <tenant>-umbrella \
  --repo https://github.com/kmor76/platform.git \
  --path deploy/tenant \
  --revision master \
  --dest-server https://kubernetes.default.svc \
  --dest-namespace argocd \
  --project default \
  --sync-policy automated --auto-prune --self-heal \
  --set-finalizer \
  --values-literal-file live/<cluster>/<tenant>/values.local.yaml
```

Если `tenant-onboarding-manager` ещё не влит в `master`, укажите в
`--revision` ветку, где он есть (например,
`feat/tenant-onboarding-manager`).

`--values-literal-file` кладёт значения в `spec.source.helm.valuesObject`.
Это **снимок**: после изменения файла root-приложение нужно обновить:

```bash
argocd app set <tenant>-umbrella \
  --values-literal-file live/<cluster>/<tenant>/values.local.yaml
```

### Вариант B. Напрямую Helm'ом

```bash
helm template <tenant> deploy/tenant \
  -f live/<cluster>/<tenant>/values.local.yaml | kubectl apply -f -
```

Чарт создаст:

- `Namespace <tenant>` с лейблом `tenant.platform/tenant=true`;
- `AppProject <tenant>`;
- `Application <tenant>-jupyterhub` (вход через Keycloak);
- `Application <tenant>-oauth2-proxy` при `common.gateway.enabled: true`;
- демо-сервис `<tenant>-gateway-demo` и его Ingress при
  `common.demo.enabled` + `common.gateway.enabled`;
- `Application <tenant>-cloudbeaver` при `common.cloudbeaver.enabled: true`;
- `ServiceAccount <tenant>-spark`, `Role`/`RoleBinding`
  `<tenant>-spark-driver`;
- `Ingress <tenant>-jupyterhub` при `common.ingress.enabled: true`.

Если в кластере несколько `core`, задайте `common.platformCore: core`:
namespace получит `tenant.platform/core=core`, и менеджер соответствующего
`core` будет обрабатывать только свои tenant'ы (см. раздел «Multi-core»).

## Шаг 4. Проверить лейбл namespace

Если namespace создан tenant-чартом, лейбл уже стоит:

```bash
kubectl get ns <tenant> --show-labels
```

Ожидаемо:

```text
tenant.platform/tenant=true
```

Если namespace создан вручную (без tenant-чарта), поставьте лейбл сами:

```bash
kubectl label namespace <tenant> tenant.platform/tenant=true
```

После этого менеджер подхватит namespace при следующем запуске CronJob.

## Шаг 5. Дождаться онбординга

CronJob `core-tenant-onboarding-manager` по умолчанию запускается каждые
5 минут (`common.tenantOnboardingManager.schedule`). Чтобы не ждать, запустите
Job вручную:

```bash
kubectl -n core create job \
  --from=cronjob/core-tenant-onboarding-manager \
  onboard-<tenant>-$(date +%s)
```

Следите за выполнением:

```bash
kubectl -n core get jobs
kubectl -n core logs job/<job-name>
```

Статус пишется в аннотации namespace:

```bash
kubectl get ns <tenant> -o yaml | grep tenant.platform/onboarding
```

Успешный результат:

```text
tenant.platform/onboarding-status: ready
tenant.platform/onboarding-ldap: ready
tenant.platform/onboarding-s3: ready
tenant.platform/onboarding-iam: ready
tenant.platform/onboarding-iceberg: ready
tenant.platform/onboarding-message: ""
```

Если статус `failed`, смотрите `onboarding-message` и логи Job'а. Следующий
запуск CronJob повторит попытку; шаги идемпотентны. Принудительно перезапустить
уже готовый tenant можно, сняв аннотации:

```bash
kubectl annotate namespace <tenant> \
  tenant.platform/onboarding-status- \
  tenant.platform/onboarding-spec-hash- \
  --overwrite
```

## Шаг 6. Проверить созданные ресурсы

### LDAP-группы

> В примерах ниже `dc=platform,dc=local` — это `common.openldap.domain`
> (для `platform.local`). Замените на свой `LDAP_ROOT`.

```bash
LDAP_PASS=$(kubectl -n core get secret core-tenant-onboarding-manager \
  -o jsonpath='{.data.LDAP_ADMIN_PASSWORD}' | base64 -d)

kubectl -n core exec core-openldap-0 -- \
  ldapsearch -x -H ldap://localhost:1389 \
  -D "cn=admin,dc=platform,dc=local" -w "$LDAP_PASS" \
  -b "ou=groups,dc=platform,dc=local" "(cn=<tenant>-*)" cn member
```

> Внутри pod'а OpenLDAP слушает `1389`; Service `core-openldap:389`
> проксирует на него. Менеджер ходит именно через Service.

Ожидаемо: группы `<tenant>-admin`, `<tenant>-member`, `<tenant>-consumer`.
У новых групп технический `member: cn=dummy,dc=...` — `groupOfNames` не
допускает группу без member. Когда появляется первый реальный пользователь,
`user-onboarding-manager` удаляет заглушку; если участников не остаётся,
возвращает её.

### S3-бакеты и IAM

```bash
S3_ENDPOINT=http://core-seaweedfs-s3.core.svc.cluster.local:8333

aws --endpoint-url "$S3_ENDPOINT" s3api head-bucket \
  --bucket <tenant>-private
aws --endpoint-url "$S3_ENDPOINT" s3api head-bucket \
  --bucket <tenant>-public

aws --endpoint-url "$S3_ENDPOINT" iam get-group \
  --group-name <tenant>-admin
aws --endpoint-url "$S3_ENDPOINT" iam list-attached-group-policies \
  --group-name <tenant>-admin

aws --endpoint-url "$S3_ENDPOINT" iam get-group \
  --group-name <tenant>-member
aws --endpoint-url "$S3_ENDPOINT" iam list-attached-group-policies \
  --group-name <tenant>-member

aws --endpoint-url "$S3_ENDPOINT" iam get-group \
  --group-name <tenant>-consumer
aws --endpoint-url "$S3_ENDPOINT" iam list-attached-group-policies \
  --group-name <tenant>-consumer
```

Для `aws` нужны admin-крепы SeaweedFS из `common.s3.accessKey` /
`common.s3.secretKey`. Удобно запускать из pod'а в кластере или через
port-forward.

Ожидаемо:

- бакеты `<tenant>-private` и `<tenant>-public`;
- IAM-группы `<tenant>-admin`, `<tenant>-member` и `<tenant>-consumer`;
- к группам привязаны одноимённые policy. SeaweedFS обычно отдаёт ARN вида
  `arn:aws:iam:::policy/<tenant>-member` (пустой accountId); точный ARN
  смотрите в выводе `list-attached-group-policies`.
- `<tenant>-admin` получает тот же S3-доступ, что и member.

### Iceberg namespaces

```bash
kubectl -n core port-forward svc/core-iceberg-metastore 8181:8181 &
curl -s http://localhost:8181/v1/namespaces/<tenant>-private | jq .
curl -s http://localhost:8181/v1/namespaces/<tenant>-public | jq .
```

Ожидаемо:

```json
{"namespace":["<tenant>-private"],"properties":{"location":"s3://<tenant>-private"}}
{"namespace":["<tenant>-public"],"properties":{"location":"s3://<tenant>-public"}}
```

Менеджер ходит в metastore напрямую, без APISIX/OPA. Это внутренний
доверенный контроллер.

## Шаг 7. Пользователи и членство (GitOps)

Пользователи заводятся не вручную, а через `PlatformUser` в git. Подробная
инструкция — [`../users/README.md`](../users/README.md).

1. Добавьте файл `live/<cluster>/<core>/users/<uid>.yaml`:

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
       - tenant: <tenant>
         role: member          # admin | member | consumer
     credentials:
       mode: generated
   ```

2. Подключите файл в `live/<cluster>/<core>/users/kustomization.yaml` и откройте PR.
   Для заранее известного пароля есть `spec.credentials.password`, но он
   предназначен только для тестовых сценариев (plaintext в git). В остальных
   случаях используйте `mode: external` с SealedSecret/SOPS. Для тестового
   стенда `spec.credentials.s3ReuseLdapCredentials: true` задаёт S3-креды
   равными LDAP: `AccessKeyId = uid`, `SecretAccessKey` = пароль (uid 4–128
   alphanumeric, пароль 8–128 символов).
3. После merge ArgoCD Application `<core>-users` применит ресурс, а
   `user-onboarding-manager` создаст:
   - LDAP-пользователя `uid=<uid>,ou=users,<LDAP_ROOT>`;
   - членство в `<tenant>-<role>`;
   - IAM-пользователя SeaweedFS и членство в IAM-группе `<tenant>-<role>`;
   - S3 access key;
   - Secret `platform-user-<uid>` с LDAP- и S3-кредами.
4. Keycloak читает каталог в режиме read-only; изменения видны в токене не
   позже TTL кэша (по умолчанию 60 секунд). Перезапуск Keycloak не нужен.

Проверка:

```bash
kubectl -n <core>-users get platformusers
kubectl -n <core>-users get platformuser ivanov -o yaml
kubectl -n <core>-users get secret platform-user-ivanov
```

### S3-доступ

Один S3 access key на пользователя выдаёт контроллер. Если пользователь
состоит в нескольких тенантах, ключ даёт объединение прав по всем его
IAM-группам. `<tenant>-admin` теперь тоже имеет S3-доступ (policy
`tenant-admin.json`, тот же RW, что у member).

### Ручной fallback

Если контроллер недоступен, пользователя можно завести вручную. Помните, что
при следующем reconcile контроллер приведёт членства к `spec.memberships`
и может снять лишние группы.

```bash
cat <<EOF | kubectl -n core exec -i core-openldap-0 -- \
  ldapmodify -x -H ldap://localhost:1389 \
  -D "cn=admin,dc=platform,dc=local" -w "$LDAP_PASS"
dn: cn=<tenant>-member,ou=groups,dc=platform,dc=local
changetype: modify
add: member
member: uid=<user>,ou=users,dc=platform,dc=local
EOF
```

### Iceberg-доступ

OPA в APISIX проверяет JWT Keycloak и группы:

| Группа | `<tenant>-private` | `<tenant>-public` |
|---|---|---|
| `<tenant>-admin` | RW | RW |
| `<tenant>-member` | RW | RW |
| `<tenant>-consumer` | — | R |

Токен выпускает Keycloak-клиент `iceberg` (пользовательский) или сервисные
клиенты `<tenant>-starrocks` (member-каталог `lakehouse`) и
`<tenant>-starrocks-consumer` (read-only каталог `lakehouse_public`) — их
создаёт `tenant-onboarding-manager`. Пользователь должен быть в соответствующей
LDAP-группе. Для LDAP-группы `<tenant>-consumer` используется только каталог
`<tenant>-starrocks-consumer` → `lakehouse_public` с доступом на чтение
`<tenant>-public`.

Если у тенанта включён StarRocks с Iceberg-каталогом, после синка проверьте:

```bash
kubectl -n <tenant> get secret <tenant>-starrocks-iceberg <tenant>-starrocks-iceberg-ro
kubectl -n <tenant> get job <tenant>-starrocks-init-iceberg-catalog <tenant>-starrocks-init-iceberg-catalog-ro
kubectl -n <tenant> logs job/<tenant>-starrocks-init-iceberg-catalog
kubectl -n <tenant> logs job/<tenant>-starrocks-init-iceberg-catalog-ro
kubectl get ns <tenant> -o jsonpath='{.metadata.annotations.tenant\.platform/onboarding-starrocks-iceberg}'
```

В StarRocks:

```sql
SHOW CATALOGS;
SET CATALOG lakehouse;
SHOW DATABASES;
SELECT * FROM lakehouse.`<tenant>-public`.<table> LIMIT 10;
```

## Шаг 8. Проверить tenant

1. JupyterHub и gateway:
   ```bash
   kubectl -n <tenant> get pods
   kubectl -n <tenant> get ingress
   kubectl -n <tenant> get svc <tenant>-oauth2-proxy <tenant>-gateway-demo
   ```
   URL при включённом ingress:
   `http://<tenant>-jupyter.<common.domain>:30080/`.
   Demo за forward-auth: `http://<tenant>-demo.<common.domain>:30080/`.

2. ArgoCD:
   ```bash
   kubectl -n argocd get applications | grep <tenant>
   argocd app get <tenant>-jupyterhub
   argocd app get <tenant>-oauth2-proxy
   # при common.starrocks.enabled:
   argocd app get <tenant>-starrocks
   kubectl -n <tenant> get starrockscluster,pods,pvc | grep starrocks
   # при common.cloudbeaver.enabled:
   argocd app get <tenant>-cloudbeaver
   kubectl -n <tenant> get deploy,svc,pvc,ingress | grep cloudbeaver
   ```

3. Вход в JupyterHub через Keycloak пользователем из LDAP-группы тенанта
   (`<tenant>-member`/`<tenant>-admin`). Проверьте, что Keycloak-клиент
   содержит оба redirect URI (шаг 1.1).

4. Demo: без сессии редиректит на Keycloak, после входа показывает заголовки
   `X-Auth-Request-*` (`User`, `Preferred-Username`, `Email`, `Groups`).

5. CloudBeaver (при включении): без сессии редиректит на Keycloak, после входа
   открывается локальный логин CloudBeaver по адресу
   `http://cloudbeaver.<tenant>-demo.<common.domain>:30080/`.

5. Проверка Iceberg/S3 из ноутбука — см. примеры в
   `images/singleuser-pyspark-iceberg/examples/`.

## Multi-core

Если в кластере несколько экземпляров `core` (`core`, `core2`, ...), каждый
менеджер по умолчанию обработает **все** namespace'ы с
`tenant.platform/tenant=true`. Чтобы разграничить:

1. В tenant-чарте:
   ```yaml
   common:
     platformCore: core
   ```
   Namespace получит `tenant.platform/core=core`.

2. В `core`-чарте:
   ```yaml
   common:
     tenantOnboardingManager:
       additionalLabelSelector: "tenant.platform/core=core"
   ```

Теперь менеджер `core` обрабатывает только tenant'ы с
`tenant.platform/core=core`, а `core2` — только свои.

## Offboarding

Менеджер offboarding **не выполняет**. Снятие лейбла или удаление namespace
не удаляет LDAP-группы, S3-бакеты, IAM-объекты и Iceberg namespaces. Удаление
ресурсов — ручная процедура, только после архивации данных:

1. Удалить tenant root-приложение:
   ```bash
   kubectl -n argocd delete app <tenant>-umbrella
   ```
   (если root-приложение создавалось с `--set-finalizer`). Это удалит и
   `Application <tenant>-jupyterhub`, и `<tenant>-oauth2-proxy` с их ресурсами.

   OIDC-клиент тенанта в Keycloak удаляется отдельно (он вне git):
   ```bash
   KC_URL='http://core-keycloak.<domain>:30080'
   ADMIN_PASSWORD='<common.keycloak.adminPassword>'
   CLIENT_ID='<tenant>'

   TOKEN=$(curl -s -X POST "$KC_URL/realms/master/protocol/openid-connect/token" \
     -d client_id=admin-cli -d grant_type=password -d username=admin \
     --data-urlencode "password=$ADMIN_PASSWORD" | jq -r .access_token)
   ID=$(curl -s -H "Authorization: Bearer $TOKEN" \
     "$KC_URL/admin/realms/platform/clients?clientId=$CLIENT_ID" \
     | jq -r '.[0].id // empty')
   [ -n "$ID" ] && curl -fsS -X DELETE -H "Authorization: Bearer $TOKEN" \
     "$KC_URL/admin/realms/platform/clients/$ID"
   ```

2. Удалить Iceberg namespaces (только пустые). Нужен активный port-forward
   из шага 6 (или запустите его снова):
   ```bash
   kubectl -n core port-forward svc/core-iceberg-metastore 8181:8181 &
   curl -X DELETE http://localhost:8181/v1/namespaces/<tenant>-private
   curl -X DELETE http://localhost:8181/v1/namespaces/<tenant>-public
   ```

3. Удалить IAM-группы и policy:
   ```bash
   for group in <tenant>-admin <tenant>-member <tenant>-consumer; do
     POLICY_ARNS=$(aws --endpoint-url "$S3_ENDPOINT" iam \
       list-attached-group-policies --group-name "$group" \
       --query 'AttachedPolicies[].PolicyArn' --output text)
     for arn in $POLICY_ARNS; do
       aws --endpoint-url "$S3_ENDPOINT" iam detach-group-policy \
         --group-name "$group" --policy-arn "$arn"
       aws --endpoint-url "$S3_ENDPOINT" iam delete-policy \
         --policy-arn "$arn"
     done
     aws --endpoint-url "$S3_ENDPOINT" iam delete-group \
       --group-name "$group"
   done
   ```

4. Удалить S3-бакеты (только пустые):
   ```bash
   aws --endpoint-url "$S3_ENDPOINT" s3api delete-bucket \
     --bucket <tenant>-private
   aws --endpoint-url "$S3_ENDPOINT" s3api delete-bucket \
     --bucket <tenant>-public
   ```

5. Удалить LDAP-группы:
   ```bash
   for role in admin member consumer; do
     kubectl -n core exec core-openldap-0 -- \
       ldapdelete -x -H ldap://localhost:1389 \
       -D "cn=admin,dc=platform,dc=local" -w "$LDAP_PASS" \
       "cn=<tenant>-${role},ou=groups,dc=platform,dc=local"
   done
   ```

> **Внимание:** удаление namespace и PVC приведёт к потере данных JupyterHub
> и ноутбуков. Сначала сделайте backup/архив.

## Устранение неполадок

- **`onboarding-status: failed`.** Смотрите `onboarding-message`,
  аннотации `onboarding-ldap|s3|iam|iceberg` и логи Job'а:
  ```bash
  kubectl -n core logs job/<job-name>
  ```
- **LDAP-шаг падает.** В версии образа `0.1.0` был баг с `receive_timeout`
  (`struct.error`); используйте `0.1.1` или новее. Проверьте, что
  `core-openldap` доступен и пароль совпадает с `common.openldap.adminPassword`.
- **IAM-шаг падает.** SeaweedFS должен быть запущен с
  `-iam.readOnly=false` (это уже в `deploy/core/values/seaweedfs.yaml`).
  Проверьте логи `core-seaweedfs-s3`: `Embedded IAM API initialized in
  writable mode`.
- **Iceberg-шаг падает.** Проверьте, что `core-iceberg-metastore` Ready и
  `ICEBERG_REST_URI` доступен из namespace `core`.
- **CronJob не запускается.** Проверьте `kubectl -n core get cronjob`,
  `suspend: false`, `schedule`, и что образ менеджера существует в registry.
- **Под не может скачать образ.** Проверьте `regcred` в `core` и
  `common.imagePullSecret`.
- **Tenant пропускается.** Если `onboarding-status=ready` и
  `onboarding-spec-hash` совпадает, менеджер сознательно пропускает tenant.
  Снимите аннотации (см. шаг 5) или включите
  `common.tenantOnboardingManager.forceReconcile: true`.
- **Имя слишком длинное.** Tenant-чарт ограничивает `common.name` 24
  символами; менеджер — 55 (из-за `<tenant>-private` в S3). Для ручного
  namespace используйте имя короче.

## См. также

- `deploy/tenant/README.md` — устройство tenant-чарта.
- `deploy/core/README.md`, раздел «tenant-onboarding-manager» — настройка
  менеджера, policy-шаблоны и ограничения.
- `deploy/core/files/s3-policies/` — шаблоны IAM policy.
- `images/tenant-onboarding-manager/README.md` — образ и его конфигурация.
