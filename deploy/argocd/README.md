# argocd-iceberg-metastore

Umbrella-чарт (app-of-apps) для **ArgoCD**: разворачивает **Apache Iceberg
REST metastore** (из OCI-чарта GitFlic) вместе с **SeaweedFS**
(S3-совместимый warehouse). Оба чарта ссылаются на **общие переменные**,
определённые один раз в блоке `common.*`.

| Приложение | Источник | Версия |
|---|---|---|
| `iceberg-metastore` | `oci://registry.gitflic.ru/helm/project/kmor76/iceberg-metastore-ci` (chart `iceberg-metastore`) | `0.1.1` |
| `seaweedfs` | `https://seaweedfs.github.io/seaweedfs/helm` (chart `seaweedfs`) | `4.53.0` |

Что рендерит чарт:

- `Namespace` (по умолчанию `iceberg`);
- `AppProject` (разрешённые источники и destination);
- два `Application`: `seaweedfs` (sync-wave 1) и `iceberg-metastore`
  (sync-wave 2), с автоматическим синком (`prune`, `selfHeal`).

## Общие переменные

Блок `common.*` в `values.yaml` — единый источник. Из него шаблоны
(`templates/_helpers.tpl`) собирают `helm.values` каждого приложения:

- **S3** (`accessKey`, `secretKey`, `bucket`, `region`, `endpoint`) —
  используются SeaweedFS (`s3.credentials.admin`, `s3.createBuckets`) и
  Iceberg (`catalog.s3.*`, `catalog.warehouse = s3://<bucket>/warehouse`);
- **PostgreSQL** (`database`, `user`, `password`, `storageSize`) — для
  встроенного в iceberg-чарт JdbcCatalog backend;
- **PVC SeaweedFS** (`seaweedfsStorage.master/volume/filer`);
- **StorageClass**, **imagePullSecret**, **namespace**.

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
3. В ArgoCD зарегистрирован публичный helm-репозиторий:
   `https://seaweedfs.github.io/seaweedfs/helm`.
4. В namespace (`iceberg`) создан Secret `regcred` для pull приватного
   образа `iceberg-rest`:
   ```bash
   kubectl create ns iceberg
   kubectl -n iceberg create secret docker-registry regcred \
     --docker-server=registry.gitflic.ru \
     --docker-username=<логин> \
     --docker-password=<транспортный токен>
   ```
   Имя секрета настраивается: `common.imagePullSecret`.

## Установка

```bash
# 1. Оверлей с реальными значениями (НЕ коммитить)
cp deploy/argocd/values.example.yaml deploy/argocd/values.local.yaml
$EDITOR deploy/argocd/values.local.yaml   # s3 ключи, pg-пароль

# 2. Проверка
helm lint deploy/argocd
helm template deploy/argocd -f deploy/argocd/values.local.yaml

# 3. Применить (создаст Namespace, AppProject, 2 Application)
helm template deploy/argocd -f deploy/argocd/values.local.yaml | kubectl apply -f -
```

Либо использовать как root-приложение ArgoCD: `repoURL` = git-репозиторий,
`path` = `deploy/argocd`, `type` = `helm`, и то же значение `values`.

ArgoCD сам синкает приложения; порядок обеспечивается sync-wave.

## Проверка после синка

```bash
kubectl -n iceberg get pods
kubectl -n iceberg get svc iceberg-metastore seaweedfs-s3

# REST API метастора
kubectl -n iceberg port-forward svc/iceberg-metastore 8181:8181 &
curl http://localhost:8181/v1/config
```

Данные таблиц пишутся в `s3://lakehouse/warehouse` (бакет создаёт
post-install hook SeaweedFS).
