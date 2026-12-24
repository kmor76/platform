# QUICKSTART: кластер с одним `core` и одним `tenant`

Пошаговое развёртывание платформы в существующем Kubernetes-кластере через
**ArgoCD** (CLI запускается в Docker) с помощью umbrella-чартов `deploy/core`
и `deploy/tenant`. Развертывание k3s+ArgoCD реализовано в соседнем проекте: 
https://github.com/kmor76/k8s-setup

В результате будут созданы:

- namespace **`core`**: SeaweedFS, OpenLDAP, PostgreSQL + Keycloak, Iceberg REST
  metastore, APISIX + OPA, оператор StarRocks, `tenant-onboarding-manager` и
  `user-onboarding-manager`;
- namespace **`tenant`**: JupyterHub (вход через Keycloak), `oauth2-proxy`,
  демо-сервис, CloudBeaver, StarRocks (`shared-data`) и RBAC для Spark;
- пользователи `PlatformUser` из `live/cluster1/core/users/`:
  `ivanivanov` (роль `member`) и `vasyavasin` (роль `consumer`).

Развёртывание выполняется из готового оверлея **`live/cluster1`** — в нём уже
настроены S3/LDAP/Keycloak, StarRocks, CloudBeaver, Iceberg-каталог и
пользователи. Для другого стенда достаточно заменить `common.domain` в
`live/cluster1/core/values.local.yaml` и
`live/cluster1/tenant/values.local.yaml` (см. шаг 2.1).

Команды ниже используют имена по умолчанию `core` и `tenant`. Если вы меняете
имена (`common.name`), поменяйте и переменные окружения из шага 0.

> Подробное описание чартов и возможных настроек:
> `deploy/core/DEPLOYMENT.md`, `deploy/tenant/README.md`,
> `deploy/tenant/onboarding.md`, `deploy/users/README.md`, `live/README.md`.

---

## Предпосылки

- Kubernetes-кластер с доступом через `kubectl`.
- Установленный **ArgoCD** в namespace `argocd`.
- Установленный **ingress-nginx**; в примерах его Service опубликован NodePort
  `80:30080` (проверьте свой порт и при необходимости поменяйте `HTTP_PORT`).
- Установлены `kubectl`, `docker`, `curl`, `jq`, `openssl`.
- Все образы платформы публичные; `imagePullSecret` не нужен, если вы не
  используете приватное зеркало.
- **Все команды выполняются из корня репозитория** — это важно для Docker-CLI
  ArgoCD и путей `/work/...`.

Проверка предпосылок:

```bash
kubectl cluster-info
kubectl get nodes -o wide
kubectl -n argocd get pods
kubectl -n ingress-nginx get svc
docker version --format '{{.Server.Version}}'
```

---

## 0. Переменные окружения

```bash
export CLUSTER=cluster1
export CORE=core
export TENANT=tenant
export NODE_IP=89.169.137.103          # IP ноды/кластера, доступный снаружи
export DOMAIN="${NODE_IP}.nip.io"
export HTTP_PORT=30080                 # NodePort 80 ingress-nginx
export ARGOCD_HOST="${NODE_IP}:30090"  # NodePort ArgoCD HTTP
export REPO_URL="https://github.com/kmor76/platform.git"
export REVISION="master"
```

`common.domain` в `core` и `tenant` должен совпадать. Для тестового стенда без
DNS удобно использовать `<IP>.nip.io`. Значение `NODE_IP` подставьте своё —
имя домена в обоих файлах `values.local.yaml` нужно заменить на `${DOMAIN}`.

---

## 1. ArgoCD CLI через Docker

CLI должен соответствовать версии ArgoCD-сервера. В примерах — `v3.6.1`.

```bash
docker pull quay.io/argoproj/argocd:v3.6.1

alias argocd='docker run --rm -it \
  --user "$(id -u):$(id -g)" \
  -e HOME=/home/argocd \
  -v "$HOME/.config/argocd:/home/argocd/.config/argocd" \
  -v "$PWD:/work" \
  -w /work \
  --entrypoint argocd \
  quay.io/argoproj/argocd:v3.6.1'
```

Флаги alias обязательны:

- `--user` и `-e HOME=/home/argocd` — чтобы конфиг записывался в смонтированную
  директорию, а не внутрь контейнера;
- `-v "$PWD:/work"` — чтобы `--values-literal-file` видел файлы репозитория по
  пути `/work/...`.

Вход в ArgoCD:

```bash
argocd login "$ARGOCD_HOST"
# 1) на вопрос про TLS ответьте y
# 2) username: admin
# 3) password: <пароль ArgoCD>
```


Статусы развёртывания удобнее проверять в **ArgoCD UI**:

```text
http://${ARGOCD_HOST}/
```

Войдите под `admin` и паролем ArgoCD — на странице **Applications** видны
Sync Status и Health Status всех root- и дочерних приложений.

Проверка CLI:

```bash
argocd version --client
```

---

## 2. Подготовить и развернуть `core`

### 2.1. Оверлей инстанса `core` из `live/cluster1`

Готовый оверлей уже лежит в `live/cluster1/core/values.local.yaml`; рядом
находятся пользователи `live/cluster1/core/users/` (`ivanivanov.yaml`,
`vasyavasin.yaml` и `kustomization.yaml`). 

Для деплоя на свой кластер замените **только `common.domain`** в обоих файлах
`live/cluster1` — `core` и `tenant`:

```bash
# Заменить домен на ${DOMAIN} (сохраняется резервная копия *.bak)
sed -i.bak "s|domain: 89.169.137.103.nip.io|domain: ${DOMAIN}|" \
  live/cluster1/core/values.local.yaml \
  live/cluster1/tenant/values.local.yaml
```

Также убедитесь, что:

- `common.name: core`, `common.cluster: cluster1`;
- `common.ingress.httpPort: 30080`;
- `common.keycloak.ingress.enabled: true`;
- `common.starrocksOperator.enabled: true` (нужен для StarRocks тенанта);
- `common.tenantOnboardingManager.additionalLabelSelector: "tenant.platform/core=core"`.

В `live/cluster1/core/values.local.yaml` уже заданы dev-секреты S3, OpenLDAP,
Keycloak и PostgreSQL Iceberg. Для реального стенда замените их на свои.

### 2.2. Передать values и пользователей

`live/cluster1/core/values.local.yaml` передаётся в root-приложение с диска
через `--values-literal-file` (путь внутри Docker-контейнера:
`/work/live/cluster1/core/values.local.yaml`), поэтому коммитить его для
деплоя не нужно.

Каталог `live/cluster1/core/users/` (`ivanivanov.yaml`, `vasyavasin.yaml`,
`kustomization.yaml`) читается Application `<core>-users` из git — изменения в
нём нужно закоммитить и запушить в ветку `REVISION`. 

> Параметры `common.userOnboardingManager.users.repoURL` и
> `common.userOnboardingManager.users.revision` передаются в команде через
> `--helm-set`, чтобы Application `<core>-users` читал пользователей из вашего
> репозитория и ветки (для форка поменяйте `REPO_URL`/`REVISION`).

### 2.3. Создать root-приложение `core-umbrella`

```bash
argocd app create "${CORE}-umbrella" \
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

ArgoCD создаст `Namespace core`, `AppProject core`, дочерние Application
(`core-seaweedfs`, `core-openldap`, `core-keycloak-postgresql`,
`core-keycloak`, `core-iceberg-metastore`, `core-apisix`, `core-users`) и
OPA-манифесты. Порядок обеспечивается sync-wave.

### 2.4. Дождаться готовности `core` и проверить

Откройте **ArgoCD UI** (`http://${ARGOCD_HOST}/` → Applications) и дождитесь
статуса `Synced`/`Healthy` у `core-umbrella` и всех дочерних приложений
`core-*` (`core-seaweedfs`, `core-openldap`, `core-keycloak-postgresql`,
`core-keycloak`, `core-iceberg-metastore`, `core-apisix`, `core-users`,
`core-starrocks-operator`).

```bash
kubectl -n "$CORE" get pods
kubectl -n "$CORE" get svc,ingress
kubectl -n "$CORE" get cronjob "${CORE}-tenant-onboarding-manager"
kubectl -n "${CORE}-users" get platformusers
```

Дождитесь, пока поды `seaweedfs`, `openldap`, `keycloak`, `keycloak-postgresql`,
`iceberg-metastore`, `apisix`, `opa`, `tenant-onboarding-manager` и
`user-onboarding-manager` будут в состоянии `Running/Completed`.

> **Оговорка про `core-users`.** Application `core-users` и пользователи
> `PlatformUser` из `live/cluster1/core/users/` появятся, но пользователи
> (`ivanivanov`, `vasyavasin`) останутся не в `Ready`, пока не развёрнут
> тенант и `tenant-onboarding-manager` не создаст LDAP-группы
> `<tenant>-admin` / `<tenant>-member` / `<tenant>-consumer` (шаги 3–4).
> `user-onboarding-manager` ждёт эти группы, поэтому на данном этапе
> `Ready=False` у пользователей — это нормально. Application `core-users`
> при этом может быть `Synced`/`Healthy`.

Не переходите к шагу 3, пока `core` не готов: `tenant-onboarding-manager`
должен запуститься и обработать namespace тенанта.

---

## 3. Подготовить и развернуть `tenant`

### 3.1. Оверлей инстанса `tenant` из `live/cluster1`

Оверлей уже лежит в `live/cluster1/tenant/values.local.yaml` и рассчитан на
работу с `core` из `live/cluster1`. `common.domain` должен совпадать с
доменом `core` (заменяется в шаге 2.1).

В `live/cluster1/tenant/values.local.yaml` уже включены:

- `common.platformCore: core`, `common.name: tenant`;
- `common.ingress.enabled: true`, `className: nginx`, `httpPort: 30080`;
- OIDC-клиент `tenant` (`common.oidc.*`) и `oauth2-proxy` (`common.gateway.*`);
- демо-сервис (`common.demo.enabled: true`) и CloudBeaver
  (`common.cloudbeaver.enabled: true`);
- StarRocks `common.starrocks.enabled: true`, `mode: shared-data`,
  Iceberg-каталог (`common.starrocks.iceberg.enabled: true`), LDAP и TLS
  (`common.starrocks.ldap.enabled: true`, `common.starrocks.ssl.enabled: true`);
- JupyterHub OAuth (`common.jupyterhub.oauth.enabled: true`).

Секреты (`oidc.clientSecret`, `gateway.cookieSecret`,
`jupyterhub.proxySecretToken`, пароли StarRocks) уже заданы dev-значениями.
Для реального стенда их нужно заменить:

```bash
openssl rand -hex 32                          # oidc.clientSecret
openssl rand -hex 32                          # jupyterhub.proxySecretToken
deploy/tenant/scripts/gen-cookie-secret.sh    # gateway.cookieSecret
```

`live/cluster1/tenant/values.local.yaml` передаётся в root-приложение с диска
через `--values-literal-file` (путь внутри Docker-контейнера:
`/work/live/cluster1/tenant/values.local.yaml`), поэтому коммитить и пушить его
не нужно.

### 3.2. Создать root-приложение `tenant-umbrella`

```bash
argocd app create "${TENANT}-umbrella" \
  --repo "$REPO_URL" \
  --path deploy/tenant \
  --revision "$REVISION" \
  --project default \
  --dest-server https://kubernetes.default.svc \
  --dest-namespace argocd \
  --sync-policy automated --auto-prune --self-heal \
  --set-finalizer \
  --values-literal-file "/work/live/cluster1/tenant/values.local.yaml"
```


### 3.3. Проверить tenant

Откройте **ArgoCD UI** (`http://${ARGOCD_HOST}/` → Applications) и дождитесь
статуса `Synced`/`Healthy` у `tenant-umbrella` и дочерних приложений
`tenant-*` (`tenant-jupyterhub`, `tenant-oauth2-proxy`, `tenant-starrocks`,
`tenant-cloudbeaver`).

```bash
kubectl get ns "$TENANT" --show-labels
kubectl -n "$TENANT" get pods
kubectl -n "$TENANT" get svc,ingress
kubectl -n "$TENANT" get sa "${TENANT}-spark"
kubectl -n "$TENANT" get role,rolebinding "${TENANT}-spark-driver"
```

Ожидаемые публичные адреса:

- JupyterHub: `http://tenant-jupyter.<DOMAIN>:30080/`
- демо-сервис за forward-auth: `http://tenant-demo.<DOMAIN>:30080/`
- CloudBeaver: `http://cloudbeaver.tenant-demo.<DOMAIN>:30080/`

Проверка редиректа на Keycloak (ожидается `302`):

```bash
curl -sI "http://${TENANT}-jupyter.${DOMAIN}:${HTTP_PORT}/" | head -5
curl -sI "http://${TENANT}-demo.${DOMAIN}:${HTTP_PORT}/" | head -5
```

---

## 4. Дождаться онбординга тенанта

`tenant-onboarding-manager` в `core` — CronJob с расписанием `* * * * *`
(раз в минуту; задаётся `common.tenantOnboardingManager.schedule` в
`live/cluster1/core/values.local.yaml`). При каждом запуске он ищет namespace с
лейблом `tenant.platform/tenant=true` и создаёт LDAP-группы, S3-бакеты,
IAM-группы, Iceberg namespaces и OIDC-клиента тенанта в Keycloak. Обычно
достаточно подождать до минуты до следующего запуска CronJob.

Следите за выполнением:

```bash
kubectl -n "$CORE" get jobs
JOB="$(kubectl -n "$CORE" get jobs \
  --sort-by=.metadata.creationTimestamp -o name | tail -1)"
kubectl -n "$CORE" logs "$JOB" --tail=100
```

Статус пишется в аннотации namespace:

```bash
kubectl get ns "$TENANT" -o yaml | grep tenant.platform/onboarding
```

Ожидаемо:

```text
tenant.platform/onboarding-status: ready
tenant.platform/onboarding-ldap: ready
tenant.platform/onboarding-s3: ready
tenant.platform/onboarding-iam: ready
tenant.platform/onboarding-iceberg: ready
tenant.platform/onboarding-oidc: ready
tenant.platform/onboarding-message: ""
```

Если статус `failed` — смотрите `onboarding-message` и логи Job'а; следующий
запуск CronJob повторит шаги (они идемпотентны).

### Проверка групп и пользователей через LDAP UI (phpLDAPadmin)

В `core` развёрнута веб-панель phpLDAPadmin (Service
`core-openldap-phpldapadmin:80`). Откройте её через `port-forward`:

```bash
kubectl -n "$CORE" port-forward svc/"${CORE}-openldap-phpldapadmin" 8080:80
```

Затем откройте в браузере <http://localhost:8080/> и войдите:

- **Login DN**: `cn=admin,dc=platform,dc=local` (для `common.openldap.domain:
  platform.local`; если домен другой — `cn=admin,dc=<domain>,dc=<tld>`);
- **Password**: значение `common.openldap.adminPassword` из
  `live/cluster1/core/values.local.yaml`. Его также можно получить из Secret:

  ```bash
  kubectl -n "$CORE" get secret "${CORE}-tenant-onboarding-manager" \
    -o jsonpath='{.data.LDAP_ADMIN_PASSWORD}' | base64 -d; echo
  ```

В дереве каталога проверьте:

1. **`ou=groups`** — должны быть группы тенанта:
   - `tenant-admin`,
   - `tenant-member`,
   - `tenant-consumer`.

   Откройте группу и посмотрите атрибут `member`:
   - в `tenant-member` должен быть
     `uid=ivanivanov,ou=users,dc=platform,dc=local`;
   - в `tenant-consumer` — `uid=vasyavasin,ou=users,dc=platform,dc=local`;
   - в `tenant-admin` может оставаться технический
     `cn=dummy,dc=platform,dc=local`, пока в группе нет реальных пользователей.

2. **`ou=users`** — должны быть учётные записи:
   - `platform-admin` (встроенная учётка),
   - `ivanivanov`,
   - `vasyavasin`.

Пользователи появятся в `ou=users` только после того, как
`user-onboarding-manager` обработает соответствующие `PlatformUser`
(см. шаг 5). Если пользователя ещё нет, проверьте статус `PlatformUser` и логи
контроллера:

```bash
kubectl -n "${CORE}-users" get platformusers
kubectl -n "$CORE" logs deploy/"${CORE}-user-onboarding-manager" --tail=100
```

---

## 5. Пользователи `PlatformUser`

Пользователи описаны в git в каталоге `live/<cluster>/<core>/users/`.
Application `<core>-users` синкает их в namespace `<core>-users`, а
`user-onboarding-manager` создаёт LDAP-учётку, членства, S3 IAM-пользователя,
access key и Secret с кредами.

> **Важно: пользователь создаётся успешно только после развёртывания
> тенанта.** Контроллер `user-onboarding-manager` добавляет пользователя в
> LDAP-группы `<tenant>-admin` / `<tenant>-member` / `<tenant>-consumer`
> (и одноимённые IAM-группы), а эти группы создаёт
> `tenant-onboarding-manager` в `core` только после появления namespace
> тенанта с лейблом `tenant.platform/tenant=true` (шаги 3–4). Поэтому
> `PlatformUser` может появиться в namespace `<core>-users` сразу после
> синка `core`, но его `READY` останется `False` (или в статусе будет ошибка
> про отсутствующий тенант/группу), пока онбординг тенанта не завершится со
> статусом `onboarding-status: ready`. Это ожидаемо — дождитесь шага 4.

В `live/cluster1/core/users/` уже лежат два пользователя:

- `ivanivanov.yaml` — роль `member` в тенанте `tenant` (RW в
  `tenant-private`/`tenant-public`, используется для входа в JupyterHub и
  ноутбука проверки);
- `vasyavasin.yaml` — роль `consumer` в тенанте `tenant` (read-only в
  `tenant-public`).

Оба подключены в `live/cluster1/core/users/kustomization.yaml`:

```yaml
apiVersion: kustomize.config.k8s.io/v1beta1
kind: Kustomization
resources:
  - ivanivanov.yaml
  - vasyavasin.yaml
```

Пример `ivanivanov.yaml`:

```yaml
apiVersion: platform.openlh.dev/v1alpha1
kind: PlatformUser
metadata:
  name: ivanivanov
spec:
  uid: ivanivanov
  displayName: Ivan Ivanov
  email: ivanivanov@example.com
  memberships:
    - tenant: tenant
      role: member
  credentials:
    mode: generated
    password: "ivanivanov"
    s3ReuseLdapCredentials: true
  deletionPolicy: Disable
```

Аналогично `vasyavasin.yaml` отличается `uid`/`name: vasyavasin`, `role:
consumer` и `password: "vasyavasin"`.

> `metadata.name` должен быть в нижнем регистре и совпадать с `spec.uid`.
> `password` и `s3ReuseLdapCredentials: true` — тестовый режим (plaintext в
> git; S3 AccessKeyId = uid, SecretAccessKey = пароль). Для production
> используйте `credentials.mode: external` с SealedSecret/SOPS.

Новый пользователь добавляется так:

```bash
cp deploy/users/examples/user.yaml \
  "live/$CLUSTER/$CORE/users/<uid>.yaml"
$EDITOR "live/$CLUSTER/$CORE/users/<uid>.yaml"
$EDITOR "live/$CLUSTER/$CORE/users/kustomization.yaml"  # добавить <uid>.yaml
```

Закоммитьте и запушьте изменения. После синка `core-users` (и завершения
онбординга тенанта из шага 4) проверьте:

```bash
kubectl -n "${CORE}-users" get platformusers
kubectl -n "${CORE}-users" get platformuser ivanivanov -o yaml
kubectl -n "${CORE}-users" get platformuser vasyavasin -o yaml
kubectl -n "${CORE}-users" get secret platform-user-ivanivanov platform-user-vasyavasin
kubectl -n "$CORE" logs deploy/"${CORE}-user-onboarding-manager" --tail=100
```

Ожидаемо:

- у `ivanivanov` — `Ready=True`, `ldapMemberships: [tenant-member]`,
  `s3Groups: [tenant-member]`;
- у `vasyavasin` — `Ready=True`, `ldapMemberships: [tenant-consumer]`,
  `s3Groups: [tenant-consumer]`.

Получить LDAP-пароли (в `cluster1` они фиксированные, но команда универсальна):

```bash
kubectl -n "${CORE}-users" get secret platform-user-ivanivanov \
  -o jsonpath='{.data.LDAP_PASSWORD}' | base64 -d; echo
kubectl -n "${CORE}-users" get secret platform-user-vasyavasin \
  -o jsonpath='{.data.LDAP_PASSWORD}' | base64 -d; echo
```

У `vasyavasin` роль `consumer`: доступ только на чтение в `tenant-public`,
поэтому по умолчанию он не входит в список `common.oidc.allowedGroups`
(`tenant-member`, `tenant-admin`) и не пускается в JupyterHub/demo. Для
проверки ноутбука используется `ivanivanov`.

---

## 6. Итоговая проверка

```bash
# ArgoCD: статусы приложений core и tenant смотрите в ArgoCD UI
# http://${ARGOCD_HOST}/ -> Applications (ожидается Synced/Healthy)

# Поды
kubectl -n "$CORE" get pods
kubectl -n "$TENANT" get pods

# Онбординг и пользователи
kubectl get ns "$TENANT" -o jsonpath='{.metadata.annotations.tenant\.platform/onboarding-status}{"\n"}'
kubectl -n "${CORE}-users" get platformusers

# Публичные URL
echo "ArgoCD UI:  http://${ARGOCD_HOST}/"
echo "JupyterHub: http://${TENANT}-jupyter.${DOMAIN}:${HTTP_PORT}/"
echo "Demo:       http://${TENANT}-demo.${DOMAIN}:${HTTP_PORT}/"
echo "CloudBeaver: http://cloudbeaver.${TENANT}-demo.${DOMAIN}:${HTTP_PORT}/"
echo "Keycloak:   http://${CORE}-keycloak.${DOMAIN}:${HTTP_PORT}/"
```

---

## 7. Войти в JupyterHub и проверить ноутбук `spark-starrocks-iceberg.ipynb`

1. Убедитесь, что под ноутбука пользователя `ivanivanov` запущен или создаётся:

   ```bash
   kubectl -n "$TENANT" get pods | grep jupyter
   ```

2. Откройте JupyterHub:

   ```text
   http://tenant-jupyter.<DOMAIN>:30080/
   ```

   Войдите через Keycloak пользователем `ivanivanov` с паролем `ivanivanov`
   (или паролем из Secret `platform-user-ivanivanov`). После первого входа
   Keycloak может подхватывать LDAP-пользователя до ~60 секунд — при ошибке
   входа подождите и повторите.

3. Откройте JupyterLab и загрузите ноутбук из репозитория:
   `images/singleuser-pyspark-iceberg/examples/spark-starrocks-iceberg.ipynb`.
   В JupyterLab используйте **Upload Files** (или drag-and-drop) и положите файл
   в домашний каталог `/home/jovyan`.

4. В первой ячейке **«1. Параметры»** проверьте значения по умолчанию — они
   соответствуют `live/cluster1`:

   - `CORE_NAME = "core"`, `TENANT = "tenant"`;
   - `CORE_DOMAIN` — должен совпадать с `${DOMAIN}` (по умолчанию в ноутбуке
     указан `89.169.137.103.nip.io`; если вы заменили `common.domain` в шаге
     2.1, замените `CORE_DOMAIN` в этой ячейке на свой домен);
   - `ICEBERG_USER = "ivanivanov"`, `ICEBERG_PASSWORD = "ivanivanov"`;
   - `S3_ACCESS_KEY_ID = "ivanivanov"`, `S3_SECRET_ACCESS_KEY = "ivanivanov"`;
   - `STARROCKS_USER = "root"`, `STARROCKS_PASSWORD = "tenant"`.

5. Выполните ячейки ноутбука последовательно (например,
   **Run → Run All Cells**). Ноутбук проверит:

   - JWT Keycloak и группы `tenant-member`, ответы APISIX/OPA (`401` без
     токена, `200` с токеном);
   - создание Iceberg-таблицы и запись строк из Spark в `tenant-private`;
   - чтение и запись той же таблицы из StarRocks;
   - создание таблицы StarRocks в `tenant-public`, чтение и запись в неё из
     Spark;
   - взаимную видимость строк между Spark и StarRocks.

6. Успешный результат — все проверки `PASS` и итоговая строка:

   ```text
   Все проверки Spark ↔ StarRocks через Iceberg REST прошли.
   ```

   По умолчанию ноутбук оставляет тестовые таблицы в `tenant-private` и
   `tenant-public`. Чтобы удалить их после проверки, выполните последнюю
   ячейку с переменной окружения `CLEANUP=1` (например,
   `os.environ["CLEANUP"] = "1"` перед запуском ячейки «9. Уборка тестовых
   таблиц»).

Если ноутбук падает на проверке Keycloak/OPA, проверьте, что:

- `CORE_DOMAIN` в ячейке параметров совпадает с `common.domain` из
  `live/cluster1/core/values.local.yaml`;
- онбординг тенанта имеет статус `ready`,
  а `PlatformUser ivanivanov` — `Ready=True`;
- `kubectl -n "$TENANT" get pods` показывает запущенные `tenant-starrocks-fe-0`
  и `tenant-starrocks-cn-0`.

---

## Полезные примечания

- **`--values-literal-file` — это снимок.** Файл читается с диска (в Docker —
  из `/work`) в момент выполнения команды. После правки
  `live/cluster1/<name>/values.local.yaml` обновите root-приложение:

  ```bash
  argocd app set "${CORE}-umbrella" \
    --helm-set common.userOnboardingManager.users.repoURL="$REPO_URL" \
    --helm-set common.userOnboardingManager.users.revision="$REVISION" \
    --values-literal-file "/work/live/cluster1/core/values.local.yaml"
  argocd app sync "${CORE}-umbrella"

  argocd app set "${TENANT}-umbrella" \
    --values-literal-file "/work/live/cluster1/tenant/values.local.yaml"
  argocd app sync "${TENANT}-umbrella"
  ```

- **Изменения должны быть в git.** Root-приложения из `deploy/core` и
  `deploy/tenant` тянутся из ветки `--revision` репозитория `--repo`; каталог
  `live/cluster1/core/users/` для Application `<core>-users` также читается из
  git. Файлы `values.local.yaml` передаются с диска через
  `--values-literal-file` и коммита не требуют.

- **Секреты dev-стенда.** Для реального стенда не храните секреты в git —
  используйте Sealed Secrets / External Secrets / приватный репозиторий.

- **Очистка.** Если root-приложения создавались с `--set-finalizer`, удаление
  root-приложения каскадно удалит namespace и ресурсы:

  ```bash
  kubectl -n argocd delete app "${TENANT}-umbrella"
  kubectl -n argocd delete app "${CORE}-umbrella"
  ```

  Внимание: PVC и данные будут удалены. Полный порядок очистки и offboarding
  тенанта — в `deploy/tenant/onboarding.md`.
