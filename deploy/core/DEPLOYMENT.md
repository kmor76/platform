# Развёртывание platform-core в существующем кластере с ArgoCD

Инструкция по развёртыванию **umbrella-чарта (app-of-apps)** `deploy/core`
в уже существующем Kubernetes-кластере с установленным **ArgoCD**.

Чарт разворачивает совместно:

| Приложение | Источник | Версия |
|---|---|---|
| `seaweedfs` | `https://seaweedfs.github.io/seaweedfs/helm` | `4.53.0` |
| `openldap` | `https://jp-gouin.github.io/helm-openldap` (`openldap-stack-ha`) | `4.3.3` |
| `keycloak-postgresql` | `https://groundhog2k.github.io/helm-charts` (`postgres`) | `1.6.10` |
| `keycloak` | `https://codecentric.github.io/helm-charts` (`keycloakx`) | `7.4.0` |
| `iceberg-metastore` | `oci://ghcr.io/kmor76/charts/iceberg-metastore` | `0.1.0` |
| `apisix` | `https://apache.github.io/apisix-helm-chart` | `3.1.0` |

Образ `iceberg-rest` и OCI-чарт лежат в **публичном** реестре GHCR
(`ghcr.io/kmor76/...`) и доступны анонимно.

Умбрелла-чарт сам создаёт `Namespace` (`core`), `AppProject` (`iceberg`)
и ArgoCD `Application`, после чего ArgoCD синкает дочерние Helm-чарты:

- `seaweedfs` — sync-wave `1` (поднимает S3-шлюз первым);
- `openldap` — sync-wave `1` (каталог независим);
- `keycloak-postgresql` — sync-wave `1` (БД Keycloak должна быть до него);
- `keycloak` — sync-wave `2` (подключается к БД при старте);
- `iceberg-metastore` — sync-wave `2` (метастору нужен `catalog.s3.endpoint`);
- `opa` — raw-манифесты, sync-wave `2` (JWT Keycloak + группы для APISIX);
- `apisix` — sync-wave `3` (gateway перед метастором, при
  `common.apisix.enabled: true`).

---

## Шаг 0. Предпосылки

- Kubectl с доступом к кластеру, Helm.
- ArgoCD CLI (`argocd`) — установленный бинарь либо запускаемый из Docker
  (см. раздел «CLI через Docker» ниже).
- ArgoCD установлен, UI/CLI доступны.
- **ingress-nginx** уже установлен в кластере (APISIX публикуется через него;
  umbrella-чарт контроллер не разворачивает). В этом кластере его Service
  доступен по NodePort `80:30080`.
- Все образы платформы публичные (GHCR), поэтому реестровые креды для pull не
  нужны; `regcred` требуется только для приватного зеркала (см. Шаг 2).

---

## CLI через Docker (рабочий вариант для этого кластера)

CLI лежит внутри образа `quay.io/argoproj/argocd:<версия-сервера>`. Версия
клиента должна совпадать с версией сервера — у нашего ArgoCD это **v3.6.1**:

```bash
# Запускать docker из КОРНЯ репозитория: тогда $PWD = корень проекта,
# он монтируется в контейнер как /work (нужно для --values-literal-file
# и локального рендера). Конфиг ~/.config/argocd монтируется для
# персистентности логина.
alias argocd='docker run --rm -it \
  --user "$(id -u):$(id -g)" \
  -e HOME=/home/argocd \
  -v "$HOME/.config/argocd:/home/argocd/.config/argocd" \
  -v "$PWD:/work" \
  -w /work \
  --entrypoint argocd \
  quay.io/argoproj/argocd:v3.6.1'
```

> Флаги в alias обязательны при работе в Docker, иначе конфиг не сохраняется:
>
> - `--user "$(id -u):$(id -g)"` — в образе CLI бегает под пользователем
>   `argocd` (UID 999), на хосте ваш UID обычно 1000. Без этого — запись конфига
>   падает: `open /home/argocd/.config/argocd/config: permission denied`.
> - `-e HOME=/home/argocd` — с `--user 1000:1000` контейнер берёт HOME хоста
>   (`/home/<ваш-пользователь>`) из passwd, и CLI пишет конфиг **внутрь**
>   контейнера (теряется при `--rm`). Из-за этого после успешного логина
>   `argocd app list` падает с `Argo CD server address unspecified`. Явный
>   `HOME` привязывает конфиг к смонтированной папке.
> - `-v "$HOME/.config/argocd:..."` — персистентность конфига между запусками.
> - `-v "$PWD:/work"` + `-w /work` — монтирует корень проекта (docker должен
>   запускаться из корня репозитория) и делает его рабочей директорией. Благодаря
>   этому можно передавать локальные файлы (`--values-literal-file
>   /work/live/core/values.local.yaml`) и использовать относительные пути
>   внутри контейнера.

> Если Docker не может скачать образ (ошибка вроде
> `failed commit: unexpected commit digest`) — это сбой storage-слоя демона,
> лечится `docker system prune -a -f` и повторным `docker pull`.

### Особенности нашего кластера (проверено)

- ArgoCD **v3.6.1**, установлен в namespace `argocd`.
- Сервис `argocd-server` — тип `NodePort`: `80:30090`, `443:30444`.
- Сервер запущен с `server.insecure: "true"` → отдаёт **plain HTTP** даже на
  https-порту. Из-за этого:
  - извне (89.169.130.142) доступен **только HTTP-нодпорт `30090`**,
    HTTPS-нодпорт `30444` не маршрутизируется (i/o timeout);
  - CLI при первом подключении спросит
    `WARNING: server is not configured with TLS. Proceed (y/n)?` — отвечайте `y`.

### Логин (интерактивно — удобнее всего)

```bash
argocd login 89.169.130.142:30090
# 1) на промпт "not configured with TLS. Proceed (y/n)?" — ввести y
# 2) ввести username (admin) и пароль
```

### Логин (неинтерактивно, для скриптов)

```bash
argocd login 89.169.130.142:30090 --username admin --password '<ПАРОЛЬ>' <<< "y"
```

После успешного логина конфиг сохраняется в смонтированный
`~/.config/argocd`, и дальше команды идут без флагов (`app list`, `repo add`...).

> Почему не работают `--insecure --grpc-web` без промпта: до логина CLI по
> умолчанию лезет на `https://...:30090`, а порт отдаёт plain HTTP → получаем
> `connection reset by peer` / висящий handshake. Нужен либо ответ `y` на промпт,
> либо уже сохранённый конфиг после успешного логина.

---

## Шаг 1. Зарегистрировать репозитории в ArgoCD

### 1.1. Публичный OCI-реестр GHCR

Чарт `iceberg-metastore` и образ `iceberg-rest` публикуются в GHCR и доступны
анонимно: `helm registry login` и токен не нужны. Проверить доступность:

```bash
helm show chart oci://ghcr.io/kmor76/charts/iceberg-metastore --version 0.1.0
```

`repoURL` приложения (`templates/iceberg-metastore-app.yaml`) указывает на
полный путь чарта:

```
oci://ghcr.io/kmor76/charts/iceberg-metastore
```

ArgoCD нужно явно указать, что это OCI-репозиторий (`enableOCI=true`), поэтому
зарегистрируйте его repository-Secret'ом **без логина и пароля**:

```bash
kubectl create secret generic repo-ghcr-oci -n argocd \
  --from-literal=type=helm \
  --from-literal=name=ghcr-iceberg \
  --from-literal=url=oci://ghcr.io/kmor76/charts/iceberg-metastore \
  --from-literal=enableOCI=true
kubectl label secret repo-ghcr-oci -n argocd argocd.argoproj.io/secret-type=repository
```

Ключевые моменты (проверено на ArgoCD v3.6.1 с приватным реестром, для GHCR
применимо то же самое, только без кредов):

- Для OCI `repoURL` приложения должен включать схему `oci://` и полный путь
  чарта; поле `chart` всё равно обязательно.
- `url` в Secret должен **буквально совпадать** с `repoURL` приложения —
  `argocd repo add --enable-oci` может нормализовать URL, после чего точный
  матчинг не срабатывает.
- Если используется приватное зеркало GHCR — добавьте в Secret `username` и
  `password` (PAT с `read:packages`).

### 1.2. Публичные helm-репозитории

```bash
argocd repo add https://seaweedfs.github.io/seaweedfs/helm --type helm --name seaweedfs
argocd repo add https://jp-gouin.github.io/helm-openldap --type helm --name openldap
argocd repo add https://codecentric.github.io/helm-charts --type helm --name codecentric
argocd repo add https://groundhog2k.github.io/helm-charts --type helm --name groundhog2k
argocd repo add https://apache.github.io/apisix-helm-chart --type helm --name apisix
```

---

## Шаг 2. (Необязательно) Secret для приватного зеркала

Все образы платформы — `tenant-onboarding-manager`, `user-onboarding-manager`,
`singleuser-pyspark-iceberg`, `iceberg-rest`, а также образы SeaweedFS,
Keycloak, PostgreSQL и APISIX — публичные. Поэтому `regcred` не нужен:
`common.imagePullSecret` по умолчанию пуст (`""`), и секрет не создаётся.

Если образы тянутся из приватного зеркала (или ghcr.io закрыт сетевой
политикой), создайте dockerconfigjson-секрет **в целевом namespace** — он равен
`common.name` (для одного экземпляра удобно `core`, для второго `core2`) — и
задайте его имя в `common.imagePullSecret`:

```bash
kubectl create ns <name>
kubectl -n <name> create secret docker-registry regcred \
  --docker-server=ghcr.io \
  --docker-username=<логин> \
  --docker-password=<PAT с read:packages>
```

Имя секрета настраивается через `common.imagePullSecret` (по умолчанию `regcred`).

> Namespace можно не создавать вручную — umbrella-чарт тоже создаёт его
> (`templates/namespace.yaml`), но Secret `regcred` нужно создать заранее.

---

## Шаг 3. Подготовить оверлей с секретами

Скопируйте пример и заполните реальными значениями:

```bash
cp deploy/core/values.example.yaml live/core/values.local.yaml
$EDITOR live/core/values.local.yaml
```

Здесь заполняется секретное: `common.s3.accessKey`, `common.s3.secretKey`
(≥ 8 символов), `icebergMetastore.values.catalog.jdbc.password,`
`common.openldap.adminPassword` / `configPassword`,
`common.keycloak.adminPassword` / `dbPassword` и `common.gateway.clientSecret`
/ `cookieSecret` (см. «OIDC-gateway» ниже).

Gateway по умолчанию выключен (`common.gateway.enabled: false` в файле чарта):
без реальных хостов и секретов публиковать нечего. В `live/core/values.local.yaml`
включите его (`enabled: true`) и заполните:

- `common.name` — имя экземпляра: namespace, имя AppProject и префикс имён
  Application/release'ов (для одного экземпляра удобно `core`);
- `common.domain` — домен публичных хостов, например `<IP-ноды>.nip.io`. Из
  него вычисляются хосты демо-сервиса `<name>-demo.<domain>` и Keycloak
  `<name>-keycloak.<domain>` (override — `common.hosts.demoHost` /
  `common.hosts.keycloakHost`);
- `common.gateway.httpPort` — публичный порт ingress-nginx (в этом кластере
  `30080`, NodePort сервиса ingress-nginx на порт 80);
- `common.gateway.clientSecret` — секрет OIDC-клиента `gateway`; сгенерируйте
  и сохраните, он же нужен клиенту в Keycloak (см. «Клиент Keycloak для
  gateway»);
- `common.gateway.cookieSecret` — сгенерируйте командой
  `deploy/core/scripts/gen-cookie-secret.sh` (32 случайных байта в base64url).
  **Не** используйте `openssl rand -base64 32` напрямую: он даёт 44 символа с
  `+`, `/` и `=`, которые oauth2-proxy не декодирует, и под падает с
  `cookie_secret must be 16, 24, or 32 bytes`.

`common.demo.enabled` (по умолчанию `true`) выключает демо-сервис, если он
не нужен, а `common.gateway.enabled` — весь gateway (Application oauth2-proxy и
Ingress'ы).

APISIX перед `iceberg-metastore` включён по умолчанию
(`common.apisix.enabled: true`), но публикация через ingress-nginx — нет:
Ingress без реального хоста бессмысленен. Хост вычисляется из `common.domain`
как `<name>-iceberg.<domain>` (или `common.hosts.icebergHost`). В
`live/core/values.local.yaml` задайте:

- `common.domain` — домен публичных хостов, например `<IP-ноды>.nip.io`
  (тогда APISIX будет на `<name>-iceberg.<IP-ноды>.nip.io`);
- `common.apisix.ingress.enabled: true` — создать Ingress через ingress-nginx;
- `common.apisix.opa.auth.enabled` — JWT-проверка Keycloak и группы. По
  умолчанию в чарте **включена** (`true`); выключить можно явным `false`
  (тогда каталог пускает запросы без токена, и `iss`/`groups` не проверяются);
- при необходимости `common.apisix.path` (по умолчанию `/v1`),
  `common.apisix.opa.image.*` и `common.apisix.opa.auth.*`.

Внутри кластера APISIX доступен и без Ingress:
`http://<name>-apisix-gateway.<name>.svc.cluster.local/v1/config`.

> `common.openldap.adminPassword` используется дважды: как пароль
> администратора каталога и как `bindCredential` LDAP-провайдера Keycloak
> (realm `common.keycloak.realm`). Меняя его, помните, что на уже
> импортированном realm значение не обновится (см. «LDAP-федерация» в Шаге 5).

Остальное задаётся в файлах values дочерних чартов и повторяет структуру их
`values.yaml`:

- `deploy/core/values/iceberg-metastore.yaml` — образ/тег, ingress,
  PostgreSQL, `catalog.*`;
- `deploy/core/values/seaweedfs.yaml` — PVC master/volume/filer, `s3.*`,
  реплики;
- `deploy/core/values/openldap.yaml` — образ, реплики, persistence, каталог
  (`customLdifFiles` из `files/openldap/directory.ldif`);
- `deploy/core/values/keycloak-postgresql.yaml` — образ PostgreSQL, PVC,
  пользовательская БД;
- `deploy/core/values/keycloak.yaml` — образ, БД, bootstrap-администратор,
  HTTP/ingress, импорт realm с LDAP-федерацией;
- `deploy/core/values/oauth2-proxy.yaml` — values чарта `oauth2-proxy`
  (OIDC-gateway, forward-auth для ingress-nginx): provider/issuer, cookie,
  Ingress `/oauth2`, ресурсы;
- `deploy/core/values/apisix.yaml` — values чарта `apisix` (standalone-маршрут
  `/v1/*` на iceberg-metastore, плагин `opa`, Ingress через ingress-nginx);
- `deploy/core/files/opa/iceberg.rego` — политика OPA: JWT Keycloak + группы;
- `deploy/core/files/opa/iceberg_test.rego` — unit-тесты tenant/namespace RBAC;
- `deploy/core/scripts/keycloak-ensure-iceberg-client.sh` — создание клиента
  `iceberg` в существующем realm;
- `deploy/core/files/keycloak/platform-realm.json` — шаблон realm `platform`
  (LDAP-провайдер на OpenLDAP, клиенты `gateway` и `iceberg`; рендерится через
  `tpl`, см. `secrets` в `values/keycloak.yaml`);
- `deploy/core/files/openldap/directory.ldif` — каталог: корень, `ou=users`,
  `ou=groups` и глобальная учётка `platform-admin` (рендерится через `tpl`
  для `customLdifFiles`); tenant-группы и пользователей создают
  onboarding-контроллеры;
- `deploy/core/values.yaml` — только общее (`common.*`): namespace,
  storageClass, imagePullSecret, S3-endpoint/бакет/регион, `openldap.serviceName`,
  `keycloak.realm`, `gateway.*`, `demo.*`;
- `deploy/core/templates/<chart>-app.yaml` — источник, версия,
  releaseName и `syncPolicy`;
- `deploy/core/templates/demo/gateway-demo.yaml` — демо-сервис за gateway
  (raw Deployment/Service/Ingress).

> **Важно:** `live/<name>/values.local.yaml` содержит секреты dev-стенда и
> **хранится в git**: root-приложению он нужен постоянно. Папка `live/<name>/`
> — это инстанс (папка = `common.name`), см. `live/README.md`. Для реального
> стенда секреты держите вне git (Sealed Secrets, External Secrets, отдельный
> приватный репозиторий).
>
> **Миграция 0.1.0 → 0.2.0:** ключи `common.postgres.*`,
> `common.seaweedfsStorage.*`, `icebergMetastore.image.*` удалены. Пароль
> PostgreSQL переносится в
> `icebergMetastore.values.catalog.jdbc.password`.
>
> **Миграция 0.2.0 → 0.3.0:** `icebergMetastore.{repoURL,chart,targetRevision,
> releaseName}`, `seaweedfs.{...}` и блок `syncPolicy` удалены из
> `values.yaml` и перенесены в `templates/*-app.yaml`. Переопределения этих
> ключей в `live/<name>/values.local.yaml` больше не действуют.

---

## Шаг 4. Проверить и применить umbrella-чарт

### Вариант A — применить вручную (helm template + kubectl)

```bash
# из корня репозитория

# 1. Локальная проверка (без кластера)
helm lint deploy/core
helm template deploy/core -f live/core/values.local.yaml > /tmp/umbrella.yaml
#   /tmp/umbrella.yaml содержит Namespace, AppProject, Application'ы и
#   объекты демо-сервиса (при включённом gateway) — просмотрите его

# 2. Применить в кластер
helm template deploy/core -f live/core/values.local.yaml | kubectl apply -f -
```

> При обновлении с версии < 0.13.0 старые Application (`seaweedfs`,
> `openldap`, ...) останутся в кластере рядом с новыми (`<name>-seaweedfs`,
> ...), потому что изменились имена. Удалите их (и старый namespace), см.
> «Переход на 0.13.0».

ArgoCD заметит новые `Application` и синканет их автоматически
(порядок — через sync-wave: сначала wave 1 — SeaweedFS, OpenLDAP и PostgreSQL
Keycloak, затем wave 2 — Keycloak, metastore и OPA, wave 3 — APISIX и
oauth2-proxy, wave 4 — Ingress демо-сервиса).

### Вариант B — подключить как root-приложение ArgoCD (рекомендуется)

Чтобы umbrella-чарт жил в git и обновлялся через ArgoCD (без ручного
`kubectl apply`), зарегистрируйте git-репозиторий проекта и создайте
**root-приложение** (bootstrap):

```bash
# 1. Зарегистрировать git-репозиторий с umbrella-чартом в ArgoCD.
#    Репозиторий публичный — креды не нужны; для приватного форка
#    добавьте --username <github-логин> --password '<PAT>'.
argocd repo add https://github.com/kmor76/platform.git --name platform

# 2. Создать root-приложение (app-of-apps).
#    live/<name>/values.local.yaml (с секретами) передаётся через
#    --values-literal-file: CLI читает файл с машины и кладёт его целиком
#    в spec.source.helm.valuesObject.
#    --set-finalizer вешает на Application финализатор
#    resources-finalizer.argocd.argoproj.io: при удалении root-приложения
#    ArgoCD каскадно удалит управляемые им объекты (Namespace, AppProject,
#    дочерние Application), а те — свои (PVC, Secrets, StatefulSet). Без него
#    kubectl delete app core-umbrella оставит все приложения в кластере.
argocd app create core-umbrella \
  --repo git@github.com:kmor76/platform.git \
  --path deploy/core \
  --revision master \
  --project default \
  --dest-server https://kubernetes.default.svc \
  --dest-namespace argocd \
  --sync-policy automated --auto-prune --self-heal \
  --set-finalizer \
  --values-literal-file live/core/values.local.yaml
```

> **Несколько экземпляров.** Root-приложение создаётся на каждый экземпляр;
> имя приложения (`core-umbrella`, `core2-umbrella`) произвольное, а
> namespace/имена ресурсов задаёт `common.name` в values. Чтобы второй
> экземпляр брал код из другой ветки, добавьте `--revision <ветка>`. Ветка
> должна содержать уже переработанный чарт (с `common.name`), иначе она
> отрендерит старые жёсткие имена и столкнётся с первым экземпляром:
>
> ```bash
> # Второй экземпляр — своя папка в live/ (папка = common.name):
> mkdir live/core2
> cp live/core/values.local.yaml live/core2/values.local.yaml
> $EDITOR live/core2/values.local.yaml   # common.name: core2 (+ свои секреты)
>
> argocd app create core2-umbrella \
>   --repo git@github.com:kmor76/platform.git \
>   --path deploy/core --revision feat/my-branch \
>   --project default \
>   --dest-server https://kubernetes.default.svc --dest-namespace argocd \
>   --sync-policy automated --auto-prune --self-heal \
>   --set-finalizer \
>   --values-literal-file live/core2/values.local.yaml
> ```

> **CLI в Docker + `--values-literal-file`.** Флаг читает файл из файловой
> системы, где работает CLI. Используйте alias из раздела «CLI через Docker» —
> он уже монтирует корень проекта как `/work`, поэтому запускайте из корня
> репозитория и указывайте путь внутри контейнера:
>
> ```bash
> argocd app create core-umbrella \
>   --repo git@github.com:kmor76/platform.git \
>   --path deploy/core --project default \
>   --dest-server https://kubernetes.default.svc --dest-namespace argocd \
>   --sync-policy automated --auto-prune --self-heal \
>   --set-finalizer \
>   --values-literal-file /work/live/core/values.local.yaml
> ```
>
> Проверено на ArgoCD v3.6.1: весь файл попадает в
> `spec.source.helm.valuesObject` (секреты и оверлеи применяются при рендере).
> НЕ путайте с `--helm-set-file` — тот задаёт одно значение, а не весь
> values-блок.

Альтернативы для секретов, если не хочется передавать файл целиком:

1. **`--helm-set`** — задать только секретные значения по одному:
   ```bash
   --helm-set common.s3.accessKey=... --helm-set common.s3.secretKey=... \
   --helm-set icebergMetastore.values.catalog.jdbc.password=...
   ```
   Точки в пути трактуются как вложенность, поэтому пароль дочернего чарта
   задаётся именно так (это путь внутри `valuesObject` umbrella-чарта).
2. **Отдельный приватный репозиторий** с `live/<name>/values.local.yaml` +
   `--values` — файл должен лежать в git-репо, доступном repo-server'у ArgoCD.

Обратите внимание: **флаг `--type` в CLI v3.x отсутствует и не нужен** — тип
`helm` определяется автоматически по содержимому пути. После создания:

```bash
argocd app sync core-umbrella
```

Root-приложение применит umbrella, тот создаст `Namespace`, `AppProject`
и дочерние `Application` (`<name>-seaweedfs`, `<name>-openldap`,
`<name>-keycloak-postgresql`, `<name>-keycloak`, `<name>-iceberg-metastore` и
`<name>-apisix`; при `common.gateway.enabled: true` ещё и
`<name>-oauth2-proxy`), а также raw-манифесты OPA. ArgoCD синканет их
автоматически.

### Обновить значения root-приложения

`valuesObject` root-приложения — это **снимок** `live/<name>/values.local.yaml`
на момент `argocd app create`. Правки файла на диске сами в кластер не попадают,
и новые ключи (например, `common.gateway.*`, появившиеся после создания
root-app) в `valuesObject` не добавятся. Симптом: в чарте
`common.gateway.enabled` = `false` по умолчанию, поэтому gateway не
разворачивается, хотя в `live/core/values.local.yaml` он включён.

Перезаписать `valuesObject` целиком из актуального файла:

```bash
argocd app set core-umbrella \
  --values-literal-file /work/live/core/values.local.yaml
argocd app sync core-umbrella
```

Проверить, что значения доехали:

```bash
kubectl -n argocd get app core-umbrella \
  -o jsonpath='{.spec.source.helm.valuesObject.common.gateway}' | jq .
```

---

## Шаг 5. Проверка после синка

```bash
# Состояние приложений
kubectl -n <name> get pods
kubectl -n <name> get svc <name>-iceberg-metastore <name>-seaweedfs-s3 \
  <name>-openldap <name>-keycloak-http <name>-keycloak-postgresql \
  <name>-openldap-phpldapadmin <name>-apisix-gateway <name>-opa
kubectl -n <name> get ingress
argocd app list | grep -E 'seaweedfs|openldap|keycloak|iceberg|apisix'

# При common.gateway.enabled: true дополнительно
kubectl -n <name> get svc <name>-oauth2-proxy <name>-gateway-demo
argocd app list | grep oauth2-proxy

# REST API метастора (должен ответить конфигом)
kubectl -n <name> port-forward svc/<name>-iceberg-metastore 8181:8181 &
curl http://localhost:8181/v1/config

# Iceberg REST API через APISIX (нужен bearer-токен Keycloak)
TOKEN="$(curl -s -X POST \
  http://<name>-keycloak.<domain>:<common.gateway.httpPort>/realms/<realm>/protocol/openid-connect/token \
  -d client_id=iceberg -d grant_type=password \
  -d username=platform-admin -d password=platform-admin | jq -r .access_token)"
kubectl -n <name> port-forward svc/<name>-apisix-gateway 9080:80 &
curl -H "Authorization: Bearer ${TOKEN}" http://localhost:9080/v1/config

# Iceberg REST API через ingress-nginx (при common.apisix.ingress.enabled=true)
curl -s -H "Authorization: Bearer ${TOKEN}" \
  http://<name>-iceberg.<domain>:<common.gateway.httpPort>/v1/config

# OPA-политика: разрешающий запрос (headers должны быть в input)
kubectl -n <name> port-forward svc/<name>-opa 8181:8181 &
curl -s -X POST http://localhost:8181/v1/data/iceberg \
  -H 'Content-Type: application/json' \
  -d "$(jq -n --arg t "${TOKEN}" '{input:{request:{method:"GET",path:"/v1/config",headers:{authorization:("Bearer " + $t)}}}}')" | jq .

# Каталог LDAP
kubectl -n <name> port-forward svc/<name>-openldap 389:389 &
ldapsearch -x -H ldap://localhost:389 \
  -D "cn=admin,dc=platform,dc=local" -w '<common.openldap.adminPassword>' \
  -b "dc=platform,dc=local" -s base

# Веб-панель каталога (phpLDAPadmin)
kubectl -n <name> port-forward svc/<name>-openldap-phpldapadmin 8080:80 &
# http://localhost:8080/ — логин "cn=admin,dc=platform,dc=local",
# пароль common.openldap.adminPassword

# Keycloak
kubectl -n <name> port-forward svc/<name>-keycloak-http 8080:80 &
curl -s http://localhost:8080/realms/master/.well-known/openid-configuration
```

> `dc=...` — из `common.openldap.domain` (`platform.local` →
> `dc=platform,dc=local`).

### LDAP-федерация Keycloak → OpenLDAP

Realm `platform` (`common.keycloak.realm`) создаётся при первом старте Keycloak
из Secret `keycloak-realm-import` (файл `platform-realm.json` в
`/opt/keycloak/data/import`, Keycloak запущен с `--import-realm`). В realm
объявлен LDAP-провайдер `openldap`:

| Параметр | Значение |
|---|---|
| connection URL | `ldap://<common.openldap.serviceName>:389` |
| bind DN / пароль | `cn=admin,dc=...` / `common.openldap.adminPassword` |
| users DN | `ou=users,dc=...` (`usernameLDAPAttribute: uid`, `uuidLDAPAttribute: entryUUID`) |
| группы | `groupOfNames` в `ou=groups,dc=...` (по одному `member`) |
| режим | `editMode: READ_ONLY`, `importEnabled: false` — **без импорта пользователей** |

Каталог создаётся при первом старте из `files/openldap/directory.ldif`
(`customLdifFiles`): корневой объект, `ou=users`, `ou=groups` и глобальная
учётка `platform-admin`. Дефолтное дерево Bitnami
(`user01`/`user02`/`readers`) не создаётся.

| Пользователь / группа | email | пароль |
|---|---|---|
| `platform-admin` | `platform-admin@<domain>` | `platform-admin` |

Tenant-учётки (`<tenant>-admin`/`-member`/`-consumer`) деплой не создаёт:
LDAP-группы заводит `tenant-onboarding-manager` по namespace тенанта, а
пользователей и членства — `user-onboarding-manager` из `PlatformUser`.

Проверка:

```bash
# пользователи видны как федеративные: id вида f:<provider>:<username>
TOKEN=$(curl -s -X POST http://localhost:8080/realms/master/protocol/openid-connect/token \
  -d client_id=admin-cli -d grant_type=password -d username=admin \
  -d 'password=<common.keycloak.adminPassword>' | jq -r .access_token)
curl -s -H "Authorization: Bearer $TOKEN" \
  http://localhost:8080/admin/realms/platform/users \
  | jq -r '.[] | "\(.username) \(.email) \(.id)"'

# вход встроенной учёткой каталога (пароль = логин)
curl -s -X POST http://localhost:8080/realms/platform/protocol/openid-connect/token \
  -d client_id=admin-cli -d grant_type=password \
  -d username=platform-admin -d password=platform-admin | head -c 120
```

Ожидаемо: федеративный пользователь `platform-admin` с id `f:...`; вход отдаёт
`access_token`; неверный пароль — `invalid_grant`; claim `groups` содержит
`platform-admin`. Пользователи тенантов появятся после создания `PlatformUser`.

### Группы LDAP в токене

Scope `groups` (`oidc-group-membership-mapper`) входит в
`defaultDefaultClientScopes`, поэтому claim `groups` присутствует в access и
id token любого клиента realm:

```bash
curl -s -X POST http://localhost:8080/realms/platform/protocol/openid-connect/token \
  -d client_id=<client> -d grant_type=password \
  -d username=platform-admin -d password=platform-admin \
  -d scope="openid email profile groups" \
  | jq -r '.access_token' | cut -d. -f2 | tr '_-' '+/' \
  | base64 -d 2>/dev/null | jq '{groups, email, preferred_username}'
# {"groups":["platform-admin"],"email":"platform-admin@<domain>","preferred_username":"platform-admin"}
```

`full.path=false` — имена без ведущего слеша (`<tenant>-member`, не
`/<tenant>-member`).

### Актуальность данных LDAP

Периодического синка LDAP → Keycloak нет: в Keycloak full/changed sync
включается только при `importEnabled=true`, а федерация здесь read-only.
Задержку задаёт кэш пользователей:

- `cachePolicy: MAX_LIFESPAN`, `maxLifespan: 60000` — изменения
  пользователей и групп в каталоге попадают в токен не позже чем через
  60 секунд;
- первый вход пользователя (пока он не в кэше) читает данные из LDAP сразу;
- `fullSyncPeriod` / `changedSyncPeriod` = `-1` и при `importEnabled=false`
  не используются.

Сравнение поведения на стенде (Keycloak 26.8.1, изменение состава группы в
LDAP, затем запрос токена):

| `cachePolicy` | сразу | через 60 с |
|---|---|---|
| `MAX_LIFESPAN` + `maxLifespan=60000` | старое значение | новое значение |
| `NO_CACHE` | новое значение | новое значение |
| `DEFAULT` | старое | старое (до сброса кэша/рестарта) |

Принудительный сброс кэша:

```bash
curl -s -X POST -H "Authorization: Bearer $TOKEN" \
  http://localhost:8080/admin/realms/platform/clear-user-cache
```

Ограничения и особенности:

- **`clientScopes` отключает автосоздание встроенных scopes.** Как только
  в realm JSON появляется блок `clientScopes`, Keycloak не создаёт
  `profile`, `email`, `roles`, `basic`, `web-origins`, `acr` автоматически.
  Их нужно описывать явно (сделано в `platform-realm.json`); иначе из
  токена пропадут `email`, `name`, `preferred_username`, `realm_access`.
  Объявление встроенного scope одним именем (`{"name":"email"}`) создаёт
  его пустым, без мапперов — тоже не работает.
- **Импорт realm одноразовый.** `--import-realm` не перезаписывает
  существующий realm: после правки `platform-realm.json` изменения не
  применятся. Чтобы применить, удалите realm `platform` (Admin Console или
  `DELETE /admin/realms/platform` с токеном master) и пересинкайте приложение
  `keycloak`. Альтернатива на будущее — `keycloak-config-cli` (обновляет
  realm идемпотентно, без удаления).
- **Пользователи не копируются в БД Keycloak** — они читаются из каталога,
  пароли проверяются bind'ом в LDAP. Новые пользователи, добавленные в
  phpLDAPadmin, видны сразу, перезапуск Keycloak не нужен.
- **LDIF применяется только к пустому PVC.** `customLdifFiles` выполняется
  один раз при инициализации базы. Правки `files/openldap/directory.ldif`
  (или новый набор учёток) требуют удаления `data-openldap-0` /
  пересоздания приложения.
- **Старые демо-учётки не удаляются автоматически.** На стендах, развёрнутых
  до 0.20.0, пользователи и группы `tenant*`/`tenant2*` остаются в каталоге,
  потому что LDIF повторно не выполняется. Удалите их вручную (phpLDAPadmin
  или `ldapdelete`) либо пересоздайте PVC `data-openldap-0`.
- **Демо-пароль.** У встроенной учётки `platform-admin` пароль равен логину —
  это только для демонстрации. Меняйте через phpLDAPadmin или задайте свой
  `userPassword`.
- **Мапперы объявлены явно.** При импорте realm Keycloak не создаёт
  дефолтные LDAP-мапперы; без них федерация падает с ошибкой
  `User returned from LDAP has null username`.
- **`givenName`/`sn`/`mail` → `firstName`/`lastName`/`email`.** Если в
  каталоге нет `mail`, email в Keycloak будет пустым.

### Клиент Keycloak для gateway

OIDC-клиент `gateway` объявлен в `files/keycloak/platform-realm.json` и создаётся
при **первом** импорте realm. Если realm `platform` уже существует (типичный
случай для работающего стенда), `--import-realm` его не тронет — клиента нужно
создать/обновить вручную. Команда ниже идемпотентна: обновляет существующего
клиента, иначе создаёт.

```bash
# Параметры — из live/core/values.local.yaml
KC_URL=http://localhost:8080          # kubectl -n <name> port-forward svc/<name>-keycloak-http 8080:80
REALM=platform
ADMIN_USER=admin
ADMIN_PASSWORD='<common.keycloak.adminPassword>'
CLIENT_ID=gateway
CLIENT_SECRET='<common.gateway.clientSecret>'
HOST='demo.<IP-ноды>.nip.io'
HTTP_PORT=30080

TOKEN=$(curl -s -X POST "$KC_URL/realms/master/protocol/openid-connect/token" \
  -d client_id=admin-cli -d grant_type=password \
  -d "username=$ADMIN_USER" --data-urlencode "password=$ADMIN_PASSWORD" \
  | jq -r .access_token)

BODY=$(jq -n --arg id "$CLIENT_ID" --arg s "$CLIENT_SECRET" \
  --arg r "http://$HOST:$HTTP_PORT/oauth2/callback" \
  --arg o "http://$HOST:$HTTP_PORT" \
  '{clientId:$id, name:"Platform Gateway", enabled:true,
    protocol:"openid-connect", publicClient:false,
    clientAuthenticatorType:"client-secret", secret:$s,
    standardFlowEnabled:true, implicitFlowEnabled:false,
    directAccessGrantsEnabled:false, serviceAccountsEnabled:false,
    redirectUris:[$r], webOrigins:[$o],
    attributes:{"post.logout.redirect.uris":($o + "/*")}}')

ID=$(curl -s -H "Authorization: Bearer $TOKEN" \
  "$KC_URL/admin/realms/$REALM/clients?clientId=$CLIENT_ID" | jq -r '.[0].id // empty')

if [ -n "$ID" ]; then
  echo "update client $CLIENT_ID ($ID)"
  jq --arg id "$ID" '. + {id:$id}' <<<"$BODY" | curl -fsS -X PUT \
    -H "Authorization: Bearer $TOKEN" -H "Content-Type: application/json" \
    --data-binary @- "$KC_URL/admin/realms/$REALM/clients/$ID"
else
  echo "create client $CLIENT_ID"
  curl -fsS -X POST -H "Authorization: Bearer $TOKEN" \
    -H "Content-Type: application/json" --data-binary "$BODY" \
    "$KC_URL/admin/realms/$REALM/clients"
fi
```

`sslRequired` в realm задан как `none` (в JSON новых установок). На практике за
ingress-nginx это не обязательно: проверка sslRequired смотрит адрес
непосредственного клиента (пода ingress, приватный), а не `X-Forwarded-For`.
Явный `none` просто фиксирует поведение dev-стенда без TLS. Для существующего
realm при желании:

```bash
curl -fsS -X PUT -H "Authorization: Bearer $TOKEN" \
  -H "Content-Type: application/json" \
  -d "$(curl -s -H "Authorization: Bearer $TOKEN" \
        "$KC_URL/admin/realms/$REALM" | jq '.sslRequired="none"')" \
  "$KC_URL/admin/realms/$REALM"
```

Проверка клиента:

```bash
curl -s -H "Authorization: Bearer $TOKEN" \
  "$KC_URL/admin/realms/$REALM/clients?clientId=gateway" \
  | jq '.[0] | {clientId, publicClient, redirectUris, webOrigins}'
```

### Клиент Keycloak для Iceberg (`iceberg`)

APISIX/OPA проверяет JWT и группы, поэтому клиентам Iceberg нужен отдельный
Keycloak-клиент. В realm JSON он объявлен как `iceberg`; на существующем realm
его идемпотентно создаёт/обновляет скрипт:

```bash
ADMIN_PASSWORD='<common.keycloak.adminPassword>' \
  deploy/core/scripts/keycloak-ensure-iceberg-client.sh
```

Параметры скрипта задаются через env: `KEYCLOAK_URL`, `REALM`, `ADMIN_USER`,
`ADMIN_PASSWORD`, `CLIENT_ID`, `AUDIENCE`. По умолчанию используется публичный
URL стенда и клиент `iceberg`.

Клиент публичный, с `directAccessGrantsEnabled=true` — это удобно для
dev-проверок через `grant_type=password`. Для production используйте
authorization code + PKCE или confidential client с client credentials.

Проверка токена и групп:

```bash
TOKEN=$(curl -s -X POST \
  "$KC_URL/realms/$REALM/protocol/openid-connect/token" \
  -d client_id=iceberg -d grant_type=password \
  -d username=platform-admin --data-urlencode 'password=platform-admin' \
  | jq -r .access_token)

# payload токена: iss, azp=iceberg, aud содержит iceberg, groups
python3 - "$TOKEN" <<'PY'
import base64, json, sys
payload = sys.argv[1].split('.')[1]
payload += '=' * (-len(payload) % 4)
claims = json.loads(base64.urlsafe_b64decode(payload))
for key in ('iss', 'azp', 'aud', 'groups'):
    print(key, '=', claims.get(key))
PY
```

Ожидаемо:

```text
iss = http://<name>-keycloak.<IP>.nip.io:30080/realms/platform
azp = iceberg
aud = iceberg
groups = ['platform-admin']
```

Для пользователя тенанта та же проверка даёт `groups = ['<tenant>-member']`
(или `-admin`/`-consumer`); такого пользователя создаёт
`user-onboarding-manager` из `PlatformUser`.

`aud` может быть строкой (один audience) или массивом, если маппер добавляет
несколько audience.

> **`admin-cli` не подходит для проверки групп.** У него нет default scopes
> realm, поэтому в токене нет `groups`; используйте клиент `iceberg`.

### OIDC-gateway: проверка

```bash
# issuer через ingress — должен совпасть с --oidc-issuer-url
curl -s "http://<name>-keycloak.<IP>.nip.io:30080/realms/platform/.well-known/openid-configuration" | jq .issuer

# без сессии демо отдаёт 302 на Keycloak
curl -si "http://<name>-demo.<IP>.nip.io:30080/" | head -5

# логи oauth2-proxy (ошибки discovery / client_secret)
kubectl -n <name> logs deploy/<name>-oauth2-proxy --tail=50
```

Полный сценарий входа (получить `_oauth2_proxy` cookie и увидеть
`X-Auth-Request-*`) удобнее проходить в браузере: откройте
`http://<name>-demo.<IP>.nip.io:30080/`, войдите учёткой каталога (встроенная
`platform-admin`, пароль = логин, либо пользователь из `PlatformUser`), после
возврата демо-сервис покажет заголовки запроса.

### APISIX gateway + OPA

APISIX (`Application apisix`, chart 3.1.0) работает в standalone-режиме и
проксирует Iceberg REST API на `<name>-iceberg-metastore:8181`. Внешний вход — через
существующий ingress-nginx:

```
клиент ─► ingress-nginx ─► <name>-apisix-gateway:80 ─► APISIX /v1/*
                                                    ├─ opa ─► <name>-opa:8181
                                                    └──────► <name>-iceberg-metastore:8181
```

Проверка:

```bash
kubectl -n <name> get pods | grep -E 'apisix|opa'
kubectl -n <name> get svc <name>-apisix-gateway <name>-opa
kubectl -n <name> get ingress <name>-apisix

# Токен Keycloak
TOKEN="$(curl -s -X POST \
  http://<name>-keycloak.<domain>:<common.gateway.httpPort>/realms/<realm>/protocol/openid-connect/token \
  -d client_id=iceberg -d grant_type=password \
  -d username=platform-admin -d password=platform-admin | jq -r .access_token)"

# APISIX внутри кластера
kubectl -n <name> port-forward svc/<name>-apisix-gateway 9080:80 &
curl -s -H "Authorization: Bearer ${TOKEN}" http://localhost:9080/v1/config

# Через ingress-nginx (common.apisix.ingress.enabled=true)
curl -s -H "Authorization: Bearer ${TOKEN}" \
  "http://<name>-iceberg.<domain>:<common.gateway.httpPort>/v1/config"

# OPA: политика iceberg.rego
kubectl -n <name> port-forward svc/<name>-opa 8181:8181 &
curl -s -X POST http://localhost:8181/v1/data/iceberg \
  -H 'Content-Type: application/json' \
  -d "$(jq -n --arg t "${TOKEN}" '{input:{request:{method:"GET",path:"/v1/config",headers:{authorization:("Bearer " + $t)}}}}')" | jq .
```

Матрица проверки:

| Запрос | Ожидание |
|---|---|
| без `Authorization` | `401` |
| битый/просроченный токен | `401` |
| `platform-admin`, `GET /v1/config` | `200` |
| `platform-admin`, `POST /v1/namespaces` | `200/201` |
| `<tenant>-member`, `POST /v1/namespaces/<tenant>-public/tables` | `200/201` |
| `<tenant>-consumer`, `GET /v1/config` | `200` |
| `<tenant>-consumer`, `POST /v1/namespaces` | `403` |
| валидный токен, `PROPFIND` | `403` |
| `TRACE` | `405` от nginx |

Политика лежит в `deploy/core/files/opa/iceberg.rego`. Она требует JWT
Keycloak:

- `Authorization: Bearer <jwt>`;
- проверка подписи по JWKS Keycloak, `iss`, `aud`, `azp`;
- `<tenant>-admin`/`<tenant>-member` — read/write в namespace тенанта, `<tenant>-consumer` — read-only в `<tenant>-public`;
- `platform-admin` — создание/drop namespace и properties;
- `OPTIONS` — без токена;
- без/битый токен — `401`, нет группы/запрещённый метод — `403`.

Клиент `iceberg` объявлен в realm JSON для свежих установок. На уже работающем
стенде его создаёт скрипт:

```bash
ADMIN_PASSWORD='<common.keycloak.adminPassword>' \
  deploy/core/scripts/keycloak-ensure-iceberg-client.sh
```

После изменения политики (или `common.apisix.opa.auth.*`) Deployment `opa`
перезапускается автоматически: checksum-аннотация считается от
**отрендеренной** политики.

Ограничения:

- APISIX standalone создаёт ConfigMap с фиксированным именем `apisix.yaml` —
  в одном namespace допустим только один такой релиз.
- Admin API выключен; маршруты меняются только через Git.
- Ingress-nginx должен быть установлен заранее.
- Стенд без TLS (`ssl-redirect: "false"` на Ingress APISIX).
- JWT обязателен для всех `/v1*`, кроме `OPTIONS`: клиенты должны получать
  токен у Keycloak-клиента `iceberg`.
- Группы: `<tenant>-admin`/`<tenant>-member` — read/write в namespace тенанта, `<tenant>-consumer` — read-only в `<tenant>-public`; `platform-admin` — lifecycle namespace.
  Tenant-isolation по namespace пока не проверяется.
- OPA ходит за JWKS в Keycloak; кэш JWKS — `common.apisix.opa.auth.jwksCacheSeconds`.

Данные таблиц пишутся в `s3://lakehouse/warehouse` — бакет `lakehouse` создаёт
post-install hook SeaweedFS.

---

## Удаление экземпляра

Если root-приложение создано с `--set-finalizer` (см. Шаг 4), достаточно
удалить его — ArgoCD каскадно уберёт всё остальное:

```bash
# ArgoCD удалит Namespace, AppProject и дочерние Application,
# а те (через свои ресурс-финализаторы) — StatefulSet/Deployment,
# Services, ConfigMap/Secret и PVC. PV уходят по reclaimPolicy: Delete.
kubectl -n argocd delete app <name>-umbrella
```

Остальные экземпляры (`core2-umbrella`, ...) это не затрагивает — у каждого
своё root-приложение и свой namespace. Проверка, что ничего не осталось:

```bash
kubectl -n argocd get app
kubectl get ns
kubectl get pv            # PV из core должны исчезнуть (reclaimPolicy: Delete)
```

Если root-приложение создавалось **без** `--set-finalizer`, каскада не будет:
удалятся только `Namespace`/`AppProject`/`Application`-объекты, а сами
приложения останутся `Synced`. Тогда удалите их явно — у дочерних
Application финализатор уже стоит в шаблонах:

```bash
kubectl -n argocd delete app <name>-openldap <name>-keycloak \
  <name>-keycloak-postgresql <name>-seaweedfs <name>-iceberg-metastore \
  <name>-apisix <name>-oauth2-proxy
kubectl delete ns <name>
kubectl -n argocd delete appproject <name>
```

> **Внимание: PVC удаляются вместе с namespace, данные не восстановить.**
> Политика `Delete` у `local-path`-PV означает, что каталог на ноде тоже
> удаляется. Для сохранения данных сделайте бэкап (LDAP — `slapcat`,
> Keycloak/PostgreSQL — `pg_dump`) или предварительно смените
> `persistentVolumeReclaimPolicy` на `Retain`.

---

## Переход на 0.13.0 (multi-instance)

В 0.13.0 имена всех ресурсов получили префикс `common.name`, поэтому у
существующего экземпляра переименовываются release'ы и объекты:
`seaweedfs` → `core-seaweedfs`, `keycloak-http` → `core-keycloak-http` и т.д.
ArgoCD с `prune: true` удалит старые Application и создаст новые, а новые
StatefulSet'ы — новые PVC. **Данные (SeaweedFS, PostgreSQL Keycloak, LDAP,
PostgreSQL Iceberg) не переносятся.**

Переход «с нуля» (сценарий для dev-стенда):

```bash
# 1. Удалить старый root-app и дождаться очистки namespace/apps
kubectl -n argocd delete app core-umbrella
kubectl get ns core            # должен исчезнуть

# 2. Обновить live/core/values.local.yaml под новую схему:
#    common.namespace/common.project -> common.name (+ common.domain);
#    удалить common.gateway.host/keycloakHost и common.apisix.host;
#    common.s3.endpoint и common.openldap.serviceName можно оставить "".
$EDITOR live/core/values.local.yaml

# 3. Пересоздать root-app на новой версии чарта (см. Шаг 4)
argocd app create core-umbrella ... --revision master
```

Если данные всё-таки нужно сохранить — это ручная операция: удалить дочерние
Application с `--cascade=orphan`, затем пересоздать StatefulSet'ы с
`existingClaim`/`persistentVolumeClaim` на прежние PVC (имена PVC содержат
namespace, но не release, поэтому они переживут переименование, пока
namespace не удалён).

> **Realm пересоздаётся из JSON** с новыми хостами (`<name>-demo.<domain>`),
> поэтому клиенты `gateway` и `iceberg` появятся автоматически. На уже
> существующем realm правьте их вручную (команды выше).

---

## Переход на 0.17.0 (переименование API-группы PlatformUser)

В 0.17.0 группа CRD `PlatformUser` переименована:
`platform.gitflic.ru` → `platform.openlh.dev`. Это breaking change: старый CRD
`platformusers.platform.gitflic.ru` не переименовывается и не удаляется
ArgoCD автоматически (у него `Prune=false,Delete=false`).

1. Собрать и опубликовать образ `user-onboarding-manager:0.2.0`.
2. Синкнуть root-приложение: появится CRD
   `platformusers.platform.openlh.dev`, RBAC на новую группу и Deployment на
   новом образе.
3. Удалить старый CRD (каскадно удалит старые `PlatformUser`):

   ```bash
   kubectl get platformusers.platform.gitflic.ru -A -o yaml > platformusers-backup.yaml
   kubectl delete crd platformusers.platform.gitflic.ru
   ```

4. Синкнуть Application `<name>-users` — пользователи пересоздадутся в новой
   группе, контроллер обновит Secret'ы.

Подробный порядок и оговорки — `deploy/users/README.md`, «Миграция
0.16.0 → 0.17.0».

## Устранение неполадок

- **Метастор не поднимается (ImagePullBackOff)** — не создан Secret `regcred`
  или неверный токен. Проверьте `kubectl -n <name> get secret regcred`.
- **Application `OutOfSync`/`ErrImagePull` на iceberg-чарте** — OCI-репозиторий
  не зарегистрирован либо `repoURL` не является префиксом зарегистрированного
  пути. Проверьте `argocd repo list`.
- **Секрет `regcred` не находится из helm-релиза** — имя в `common.imagePullSecret`
  должно совпадать с созданным секретом.
- **CLI не коннектится (`i/o timeout` на 30444)** — извне доступен только
  HTTP-нодпорт `30090`. Проверьте: `kubectl -n argocd get svc argocd-server`
  (NodePort `80:30090`, `443:30444`).
- **CLI логинится, но команды падают с `connection reset by peer`** — сначала
  выполните `argocd login 89.169.130.142:30090` (ответьте `y` на промпт про TLS),
  дальше конфиг сохранится и команды пойдут по HTTP корректно.
- **`argocd-initial-admin-secret` не найден** — это нормально после первой смены
  пароля admin (пароль задан в `argocd-secret`). Используйте свой текущий пароль
  admin; при утере — сброс через `kubectl -n argocd patch secret argocd-secret`.
- **`401 Unauthorized` при резолве OCI-чарта (`cannot get digest ... response status
  code 401`)** — креды репозитория не применяются: репозиторий зарегистрирован
  без схемы `oci://` или CLI-командой. Исправьте секцию 1.1 (repository-Secret с
  url, буквально равным `repoURL` приложения). После исправления запустите
  `argocd app sync <app>` — кэш ошибки сам по себе не сбросится.
- **Приложение зависло в удалении (`kubectl get applications -n argocd`:
  `deletionTimestamp` задан, объект не исчезает)** — у Application остался
  финализатор, который контроллер не обрабатывает. Причина — неканонический
  `resources-finalizer.argoproj.io` (без домена `.argocd`); корректный
  финализатор — `resources-finalizer.argocd.argoproj.io`. В шаблонах чарта он
  уже исправлен; если зависло уже созданное приложение, снимите финализатор
  вручную:
  ```bash
  # список зависших
  kubectl get applications -n argocd -o custom-columns=NAME:.metadata.name,DT:.metadata.deletionTimestamp,FINALIZERS:.metadata.finalizers
  # снять финализатор у конкретного приложения
  kubectl patch app <APP_NAME> -n argocd --type=merge -p '{"metadata":{"finalizers":null}}'
  # после этого объект Application удаляется; ресурсы (если остались) чистите
  # вручную (PVC/PV, Secrets), затем удалите Namespace/AppProject:
  kubectl delete appproject <project> -n argocd
  kubectl delete ns <namespace>
  ```
  > Второй источник зависания — PVC с финализатором `pvc-protection`:
  > сначала удалите поды/PVC, дождитесь их исчезновения, и только потом
  > Namespace.
- **Keycloak в `CrashLoopBackOff` (БД/`Connection refused`)** — PostgreSQL
  (`keycloak-postgresql`) ещё не готова или не совпали пароли
  `common.keycloak.dbPassword` в БД и в Keycloak. Первый старт БД занимает
  время (init-скрипт создаёт пользовательскую БД); `dbchecker` ждёт порт, но
  не права. Проверьте `kubectl -n <name> logs keycloak-postgresql-0` и
  `kubectl -n <name> logs statefulset/keycloak`.
- **OpenLDAP не стартует / пустой каталог** — проверьте, что
  `common.openldap.domain` задан без опечаток (это `LDAP_ROOT`), а пароли в
  `live/core/values.local.yaml` совпадают с теми, которыми вы биндитесь.
  При смене домена/пароля на уже существующем PVC старые данные сохраняются: либо
  подключайтесь старыми кредами, либо пересоздайте PVC.
- **phpLDAPadmin: «Could not start TLS» / не видит сервер** — подчарт
  подключается к `<release>.<namespace>` (`core-openldap.core`) по StartTLS на
  389 и не даёт переопределить адрес. Проверьте, что `<name>-openldap` и
  `<name>-openldap-phpldapadmin` в одном namespace, а в каталоге включён
  StartTLS (`LDAP_ENABLE_TLS`). Если сервер отвергает StartTLS, панель логином
  не пользуется — проверьте
  `kubectl -n <name> logs deploy/<name>-openldap-phpldapadmin`.
- **phpLDAPadmin: вход admin'ом не проходит** — логин должен быть **полным
  DN** (`cn=admin,dc=platform,dc=local`), а не `admin`: в каталоге запись
  админа — `cn=admin` без `uid`/`posixAccount`. Пароль —
  `common.openldap.adminPassword`.
- **`iceberg-metastore` рестартует сразу после sync (CrashLoopBackOff)** — часто
  транзиентно: контейнер стартует раньше, чем готов Postgres/JdbcCatalog, а
  readiness-проба ходит на `GET /v1/config`. Дождитесь пары рестартов и
  проверьте `kubectl -n <name> get pods` (`1/1 Running`) — затем
  `curl /v1/config`.
- **`permission denied` при записи `~/.config/argocd/config` из CLI в Docker** —
  в образе CLI работает под UID 999 (`argocd`), а смонтированная папка на хосте
  принадлежит вашему UID. Добавьте в `docker run` флаг `--user "$(id -u):$(id -g)"`
  (или `chmod 777 ~/.config/argocd` — но лучше первый вариант).
- **`Argo CD server address unspecified` после успешного логина из Docker** —
  конфиг записался внутрь контейнера и потерялся при `--rm`. Причина: с
  `--user $(id -u):$(id -g)` контейнер берёт `HOME` хоста (`/home/<пользователь>`)
  из passwd. Добавьте `-e HOME=/home/argocd` (см. alias выше) и выполните
  `argocd login` заново.
- **`oauth2-proxy` в `CrashLoopBackOff`, в логах про `oidc-issuer-url` /
  `unable to discover issuer`** — `<name>-keycloak.<domain>` не резолвится
  изнутри кластера или `httpPort` не совпадает с публичным портом ingress.
  Проверьте из пода:
  `kubectl -n <name> run -it --rm t --image=curlimages/curl -- curl -sI http://<name>-keycloak.<domain>:<httpPort>/realms/platform/.well-known/openid-configuration`.
  Важно: issuer у Keycloak формируется из `Host` запроса, поэтому адрес в
  `--oidc-issuer-url` должен быть ровно тем, по которому ходит браузер.
- **Демо отдаёт 500/502 при заходе** — проверьте аннотацию `auth-url`: она
  должна указывать на Service по кластерному DNS
  (`http://<name>-oauth2-proxy.<name>.svc.cluster.local/oauth2/auth`), а не на
  `http://$host/...` — порт 80 на IP ноды не слушается (открыт только NodePort
  30080). Также убедитесь, что Ingress'ы `oauth2-proxy` и `gateway-demo`
  существуют (`kubectl -n <name> get ingress`), а сервис `<name>-oauth2-proxy` есть
  (`kubectl -n <name> get svc <name>-oauth2-proxy`).
- **После логина `502 Bad Gateway` на `/oauth2/callback`, в логах ingress-nginx
  `upstream sent too big header while reading response header`** — oauth2-proxy
  отдаёт `Set-Cookie` с id_token и refresh_token, он не влезает в дефолтный
  4k-буфер ingress-nginx. В `values/oauth2-proxy.yaml` для Ingress уже заданы
  `proxy-buffer-size: 16k` и `proxy-buffers-number: 4`; если правили аннотации
  сами — проверьте их на живом Ingress
  (`kubectl -n <name> get ingress <name>-oauth2-proxy -o yaml`).
- **Редирект после логина ведёт на `localhost`/неверный хост** — не совпали
  `--redirect-url` (собирается из `common.gateway.*`) и `redirectUris` клиента
  `gateway`. Обновите клиента командой из «Клиент Keycloak для gateway».
- **Keycloak: `HTTPS required` / 400 при логине через HTTP** — у realm
  `sslRequired=all` (или запрос пришёл не через ingress, а напрямую на под с
  внешнего адреса). Переведите в `none` (команда в «Клиент Keycloak для
  gateway»).
- **`Invalid parameter: redirect_uri`** — `redirectUris` клиента не совпадает
  с `--redirect-url` (включая порт `30080` и схему `http`).
- **Демо показывает страницу входа по кругу** — cookie не сохраняется:
  проверьте, что `--cookie-secure=false` (стенд на HTTP) и что браузер не
  блокирует cookie для `*.nip.io`. В логах oauth2-proxy при этом видны
  запросы `/oauth2/auth` без сессии.
- **`500` от ingress-nginx с `auth-signin` в логах** — аннотация
  `auth-signin` должна быть валидным URL с допустимыми nginx-переменными
  (`$escaped_request_uri` поддерживается ingress-nginx ≥ 1.10). Проверьте
  версию контроллера.
- **APISIX отдаёт 503/502 на `/v1/config`** — проверьте, что
  `iceberg-metastore` готов и его Service существует:
  `kubectl -n <name> get svc <name>-iceberg-metastore endpoints <name>-iceberg-metastore`.
  Маршрут APISIX резолвит upstream по DNS в момент запроса, поэтому рестарт
  метастора не требует рестарта APISIX.
- **APISIX отдаёт 500, в логах `opa` / `connection refused`** — OPA-под не
  готов или Service `opa` не найден. Проверьте
  `kubectl -n <name> get pods,svc <name>-opa` и
  `kubectl -n <name> logs deploy/<name>-opa --tail=50`.
- **OPA всегда возвращает `allow: false`** — проверьте путь, метод, токен и
  группу. Политика разрешает только `/v1*`, стандартные методы и требует
  валидный JWT с группой тенанта (`<tenant>-admin`/`<tenant>-member`/`<tenant>-consumer`) или `platform-admin`. Проверьте напрямую (headers
  должны быть внутри `input`, а не только HTTP-заголовком):
  `curl -s -X POST http://localhost:8181/v1/data/iceberg -H 'Content-Type: application/json' -d "$(jq -n --arg t "$TOKEN" '{input:{request:{method:"GET",path:"/v1/config",headers:{authorization:("Bearer " + $t)}}}}')" | jq .`
- **APISIX отдаёт `401 missing or invalid bearer token`** — нет заголовка
  `Authorization`, истёк токен или OPA не смог проверить подпись. Проверьте,
  что токен выпущен клиентом `iceberg`, а `iss`/`aud` совпадают с
  `common.apisix.opa.auth.*` и Keycloak.
- **APISIX отдаёт `403 ... token group is not allowed`** — токен валиден, но
  в `groups` нет подходящей группы (для write нужен `<tenant>-admin`/`<tenant>-member`).
- **OPA не может получить JWKS** — проверьте из пода OPA доступ к
  `http://<name>-keycloak-http.<name>.svc.cluster.local/realms/<realm>/protocol/openid-connect/certs`
  и `kubectl -n <name> logs deploy/<name>-opa`. При недоступном Keycloak и пустом
  кэше политика закрывает доступ.
- **Ingress APISIX не создаётся / `host` пустой** — при
  `common.apisix.ingress.enabled: true` обязательно задайте `common.domain`
  (или `common.hosts.icebergHost`); иначе рендер упадёт с ошибкой `required`.
- **Ошибка `ADMIN KEY ERROR` при синке APISIX** — в
  `values/apisix.yaml` admin-ключи должны быть непустыми и не совпадать с
  публичными дефолтами чарта. Они не используются (Admin API выключен), но
  нужны, чтобы ArgoCD не генерировал новый Secret на каждом рендере.
