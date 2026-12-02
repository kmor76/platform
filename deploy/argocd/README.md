# argocd-iceberg-metastore

Umbrella-чарт (app-of-apps) для **ArgoCD**: разворачивает **Apache Iceberg
REST metastore** (из OCI-чарта GitFlic) вместе с **SeaweedFS**
(S3-совместимый warehouse).

Values каждого дочернего чарта лежат в **отдельном файле** и повторяют
структуру default `values.yaml` этого чарта. В общем `values.yaml` остались
только значения, влияющие на работу приложения (`common.*`) и оверлеи.
Всё, что управляет развёртыванием (источник, версия, releaseName,
`syncPolicy`), задано в манифестах `templates/*-app.yaml`.

| Приложение | Источник | Версия | Values | Где задан источник |
|---|---|---|---|---|
| `iceberg-metastore` | `oci://registry.gitflic.ru/helm/project/kmor76/iceberg-metastore-ci/iceberg-metastore` (chart `iceberg-metastore`) | `0.1.1` | `values/iceberg-metastore.yaml` | `templates/iceberg-metastore-app.yaml` |
| `seaweedfs` | `https://seaweedfs.github.io/seaweedfs/helm` (chart `seaweedfs`) | `4.53.0` | `values/seaweedfs.yaml` | `templates/seaweedfs-app.yaml` |

Что рендерит чарт:

- `Namespace` (по умолчанию `iceberg`);
- `AppProject` (разрешённые источники и destination; `sourceRepos: "*"`);
- два `Application`: `seaweedfs` (sync-wave 1) и `iceberg-metastore`
  (sync-wave 2), с автоматическим синком (`prune`, `selfHeal`).

## Структура values

```
deploy/argocd/
├── values.yaml                    # только работа приложения: common.* + оверлеи
├── values/
│   ├── iceberg-metastore.yaml     # values чарта iceberg-metastore (полная копия дефолтов)
│   └── seaweedfs.yaml             # values чарта seaweedfs (полная копия дефолтов)
├── values.example.yaml            # пример оверлея с реальными значениями
├── values.local.yaml              # локальный оверлей (НЕ в git)
└── templates/
    ├── _helpers.tpl               # рендер values/<chart>.yaml + оверлей
    ├── namespace.yaml
    ├── project.yaml               # sourceRepos: "*"
    ├── seaweedfs-app.yaml         # repoURL/chart/targetRevision/releaseName/syncPolicy
    └── iceberg-metastore-app.yaml # repoURL/chart/targetRevision/releaseName/syncPolicy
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
  `seaweedfs` (`global.imagePullSecrets`);
- **StorageClass** — во все PVC обоих чартов;
- **namespace**, **project**.

Всё остальное (образ и тег iceberg, PVC-размеры SeaweedFS, PostgreSQL) —
в файлах соответствующих дочерних чартов, потому что это не общие значения.

### Оверлеи и секреты

Секреты в git не хранятся: в файлах `values/*.yaml` стоят плейсхолдеры
`CHANGE_ME`, реальные значения задаются в `values.local.yaml` через оверлеи
`icebergMetastore.values` и `seaweedfs.values` (структура — как у дочернего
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
   deploy/argocd/scripts/sync-child-values.sh seaweedfs 4.54.0
   deploy/argocd/scripts/sync-child-values.sh iceberg-metastore 0.2.0
   ```

   Скрипт ничего не перезаписывает: он скачивает upstream-чарт и печатает
   diff «upstream defaults vs наш файл». Перенесите изменения вручную,
   сохранив строки, помеченные `LOCAL:`.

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
