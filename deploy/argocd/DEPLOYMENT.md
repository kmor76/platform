# Развёртывание argocd-iceberg-metastore в существующем кластере с ArgoCD

Инструкция по развёртыванию **umbrella-чарта (app-of-apps)** `deploy/argocd`
в уже существующем Kubernetes-кластере с установленным **ArgoCD**.

Чарт разворачивает совместно:

| Приложение | Источник | Версия |
|---|---|---|
| `seaweedfs` | `https://seaweedfs.github.io/seaweedfs/helm` | `4.53.0` |
| `iceberg-metastore` | `oci://registry.gitflic.ru/helm/project/kmor76/iceberg-metastore-ci/iceberg-metastore` | `0.1.1` |

Образ `iceberg-rest` и OCI-чарт лежат в **приватном** реестре GitFlic.

Умbrella-чарт сам создаёт `Namespace` (`iceberg`), `AppProject` (`iceberg`)
и два ArgoCD `Application`, после чего ArgoCD синкает дочерние Helm-чарты:

- `seaweedfs` — sync-wave `1` (поднимает S3-шлюз первым);
- `iceberg-metastore` — sync-wave `2` (метастору нужен `catalog.s3.endpoint`).

---

## Шаг 0. Предпосылки

- Kubectl с доступом к кластеру, Helm, ArgoCD CLI (`argocd`).
- ArgoCD установлен, UI/CLI доступны.
- Логин `kmor76` и транспортный токен для реестра GitFlic
  (нужен и для OCI-чарта, и для pull приватного образа).

---

## Шаг 1. Зарегистрировать репозитории в ArgoCD

### 1.1. Приватный OCI-реестр GitFlic

Type `helm`, OCI включён, креды — транспортный токен:

```bash
argocd repo add oci://registry.gitflic.ru/helm/project/kmor76/iceberg-metastore-ci \
  --type helm --enable-oci \
  --name gitflic-iceberg \
  --username kmor76 --password '<ТРАНСПОРТНЫЙ_ТОКЕН>'
```

> **Про OCI в ArgoCD v3.x.** В `Application` поле `repoURL` указывает на
> **полный путь чарта**
> (`oci://.../iceberg-metastore-ci/iceberg-metastore`), а поле `chart` всё равно
> обязательно (требование валидации). Зарегистрированный в ArgoCD URL должен
> быть **префиксом** этого пути — как в команде выше.
> Флаг включения OCI в разных версиях ArgoCD может называться по-разному
> (`--enable-oci`, либо `--type helm` с автоопределением). Уточните под свою версию.

### 1.2. Публичный helm-репозиторий SeaweedFS

```bash
argocd repo add https://seaweedfs.github.io/seaweedfs/helm --type helm --name seaweedfs
```

---

## Шаг 2. Создать Secret `regcred` для pull приватного образа

Образ `iceberg-rest` (`registry.gitflic.ru/.../iceberg-rest:1.12.0`) приватный.
Создайте dockerconfigjson-секрет **в целевом namespace** `iceberg`:

```bash
kubectl create ns iceberg
kubectl -n iceberg create secret docker-registry regcred \
  --docker-server=registry.gitflic.ru \
  --docker-username=<логин> \
  --docker-password=<транспортный токен>
```

Имя секрета настраивается через `common.imagePullSecret` (по умолчанию `regcred`).

> Namespace можно не создавать вручную — umbrella-чарт тоже создаёт его
> (`templates/namespace.yaml`), но Secret `regcred` нужно создать заранее.

---

## Шаг 3. Подготовить оверлей с секретами

Скопируйте пример и заполните реальными значениями:

```bash
cp deploy/argocd/values.example.yaml deploy/argocd/values.local.yaml
$EDITOR deploy/argocd/values.local.yaml
```

Здесь заполняется секретное: `s3.accessKey`, `s3.secretKey` (≥ 8 символов),
`postgres.password`. Остальное (namespace, бакет, endpoint, PVC, storageClass)
по умолчанию уже задано в `values.yaml`.

> **Важно:** `values.local.yaml` содержит секреты — **не коммитить** в git.
> Рекомендуется добавить в `.gitignore` строку `deploy/argocd/values.local.yaml`.

---

## Шаг 4. Проверить и применить umbrella-чарт

### Вариант A — применить вручную (helm template + kubectl)

```bash
cd deploy/argocd

# 1. Локальная проверка (без кластера)
helm lint .
helm template . -f values.local.yaml > /tmp/umbrella.yaml
#   /tmp/umbrella.yaml содержит Namespace, AppProject, 2 Application — просмотрите его

# 2. Применить в кластер
helm template . -f values.local.yaml | kubectl apply -f -
```

ArgoCD заметит новые `Application` и синканет их автоматически
(порядок — через sync-wave: SeaweedFS, затем metastore).

### Вариант B — подключить как root-приложение ArgoCD (рекомендуется)

Чтобы umbrella-чарт жил в git и обновлялся через ArgoCD (без ручного
`kubectl apply`), зарегистрируйте git-репозиторий проекта и создайте
**root-приложение** (bootstrap):

```bash
# 1. Зарегистрировать git-репозиторий с umbrella-чартом в ArgoCD
argocd repo add https://gitflic.ru/kmor76/<repo>.git \
  --name <repo> --username <логин> --password '<токен или SSH-ключ>'

# 2. Создать root-приложение (app-of-apps)
argocd app create iceberg-umbrella \
  --repo <git-url> \
  --path deploy/argocd \
  --dest-server https://kubernetes.default.svc \
  --dest-namespace argocd \
  --helm-set-file values=values.local.yaml   # либо --values values.local.yaml (см. ниже)
```

> **Про передачу `values.local.yaml` в root-приложение.** Файл с секретами
> не должен лежать в git. Два рабочих варианта:
>
> 1. **Helm-параметр оверлея**: значения секретов передаются через
>    `argocd app set`/`--helm-set` прямо в CLI (например
>    `--helm-set common.s3.accessKey=...`), а `values.local.yaml` оставляется
>    только для локального рендера. Тогда root-приложение использует
>    `values.yaml` + встроенные `helm-set`-параметры.
> 2. **Отдельный приватный репозиторий/Values-файл**: хранить `values.local.yaml`
>    (или отдельный секретный values) в отдельном приватном git-репо и указать
>    его через `--values`:
>    ```bash
>    argocd app set iceberg-umbrella \
>      --values values.local.yaml \
>      --repo https://.../секретный-репозиторий.git
>    ```
>    (один App может ссылаться на несколько `--values`/`--helm-set` из разных
>    репозиториев, если они зарегистрированы в ArgoCD).

Указать `--path deploy/argocd`, `--type helm`. После создания:

```bash
argocd app sync iceberg-umbrella
```

Root-приложение применит umbrella, тот создаст `Namespace`, `AppProject`
и два дочерних `Application` (`seaweedfs`, `iceberg-metastore`), которые ArgoCD
синканет автоматически.

---

## Шаг 5. Проверка после синка

```bash
# Состояние приложений
kubectl -n iceberg get pods
kubectl -n iceberg get svc iceberg-metastore seaweedfs-s3
argocd app list | grep -E 'seaweedfs|iceberg'

# REST API метастора (должен ответить конфигом)
kubectl -n iceberg port-forward svc/iceberg-metastore 8181:8181 &
curl http://localhost:8181/v1/config
```

Данные таблиц пишутся в `s3://lakehouse/warehouse` — бакет `lakehouse` создаёт
post-install hook SeaweedFS.

---

## Устранение неполадок

- **Метастор не поднимается (ImagePullBackOff)** — не создан Secret `regcred`
  или неверный токен. Проверьте `kubectl -n iceberg get secret regcred`.
- **Application `OutOfSync`/`ErrImagePull` на iceberg-чарте** — OCI-репозиторий
  не зарегистрирован либо `repoURL` не является префиксом зарегистрированного
  пути. Проверьте `argocd repo list`.
- **Секрет `regcred` не находится из helm-релиза** — имя в `common.imagePullSecret`
  должно совпадать с созданным секретом.