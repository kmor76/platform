# argocd-tenant

Umbrella-чарт (app-of-apps) для **ArgoCD**: разворачивает **JupyterHub**
(интерактивные ноутбуки) в tenant-неймспейсе.

Values чарта jupyterhub лежат в **отдельном файле** и повторяют структуру
default `values.yaml` этого чарта. В общем `values.yaml` остались только
значения, влияющие на работу приложения (`common.*`) и оверлеи.
Всё, что управляет развёртыванием (источник, версия, releaseName,
`syncPolicy`), задано в манифесте `templates/jupyterhub-app.yaml`.

| Приложение | Источник | Версия | Values | Где задан источник |
|---|---|---|---|---|
| `jupyterhub` | `https://hub.jupyter.org/helm-chart` (chart `jupyterhub`) | `4.3.5` | `values/jupyterhub.yaml` | `templates/jupyterhub-app.yaml` |

Что рендерит чарт:

- `Namespace` (по умолчанию `tenant`);
- `AppProject` `tenant` (разрешённые источники и destination; `sourceRepos: "*"`);
- `Application jupyterhub` (sync-wave 1) с автоматическим синком
  (`prune`, `selfHeal`);
- `ServiceAccount`/`Role`/`RoleBinding` `spark` — RBAC для Spark-on-K8s
  (`templates/spark-rbac.yaml`).

> StarRocks НЕ входит в этот umbrella. Если понадобится — добавьте его
> по образцу «как добавить чарт» ниже.

## Структура

```
deploy/tenant/
  values.yaml                 # common.* + оверлеи (jupyterHub.values)
  values/jupyterhub.yaml      # копия default values.yaml чарта jupyterhub 4.3.5
  values.example.yaml         # шаблон для values.local.yaml (не коммитится)
  scripts/sync-child-values.sh# сверка values/<chart>.yaml с upstream
  templates/
    _helpers.tpl              # сборка helm.values (argocd.childValues)
    jupyterhub-app.yaml       # Application: источник/версия/releaseName/syncPolicy
    project.yaml              # AppProject
    namespace.yaml            # Namespace
    spark-rbac.yaml           # RBAC для Spark-on-K8s
```

## Общие переменные

Блок `common.*` в `values.yaml` — единый источник. В `values/jupyterhub.yaml`
он подставляется на «родных» путях чарта (файл рендерится через `tpl`):

| `common.*` | Куда попадает |
|---|---|
| `common.namespace` | namespace для Namespace/Application/SPARK RBAC и `spec.destination.namespace` |
| `common.project` | имя AppProject и `spec.project` приложения |
| `common.storageClass` | `singleuser.storage.dynamic.storageClass` (пусто → `null`, т.е. дефолтная) |
| `common.imagePullSecret` | top-level `imagePullSecrets` (пусто → `[]`) |
| `common.jupyterhub.proxySecretToken` | `proxy.secretToken` (обязателен) |

Секреты (`proxySecretToken`) в git не хранятся — задаются оверлеем
`values.local.yaml` (см. `values.example.yaml`). Токен обязателен: без него
чарт генерирует новый `randAlphaNum 64` при каждом рендере, и ArgoCD вечно
показывает OutOfSync.

Остальные настройки jupyterhub (образ, `defaultUrl`, `hub.config`,
`networkPolicy`, ресурсы, ingress…) задаются в `values/jupyterhub.yaml` на
путях самого чарта. Места, отличающиеся от upstream, помечены комментарием
`LOCAL:`. Разовые/секретные правки без коммита — оверлей `jupyterHub.values`.

## Spark-on-Kubernetes: RBAC и сеть

Чтобы из ноутбука можно было запускать Spark в режиме `master=k8s://`
(драйвер в поде ноутбука, экзекьюторы — отдельные поды), чарт дополнительно
создаёт `templates/spark-rbac.yaml` (ServiceAccount `spark` + Role/RoleBinding
`spark-driver` в рамках namespace) и включает в `values/jupyterhub.yaml`:

- `singleuser.serviceAccountName: spark` и
  `hub.config.KubeSpawner.automount_service_account_token: true`
  — иначе токен SA в под ноутбука не монтируется (kubespawner по умолчанию его
  не монтирует) и Spark не сможет создавать поды.

### NetworkPolicy отключены

Сетевых ограничений в `tenant` нет — это осознанное решение для dev-кластера:

- `hub.networkPolicy.enabled`, `proxy.chp.networkPolicy.enabled`,
  `proxy.traefik.networkPolicy.enabled`, `singleuser.networkPolicy.enabled` —
  все `false`, поэтому чарт не создаёт ни одного объекта `NetworkPolicy`;
- `singleuser.cloudMetadata.blockWithIptables: false` — в поды ноутбуков не
  добавляется привилегированный initContainer, блокирующий
  `169.254.169.254:80` через iptables.

Следствия: ноутбуки (и все поды в `tenant`) имеют неограниченный входящий и
исходящий трафик; изоляция от `core` и `kube-system` отсутствует. На bare-metal
кластере cloud metadata server недоступен, но **при переезде в облако это
SSRF-риск** — тогда верните ограничения, выставив `enabled: true` и описав
нужные правила в `singleuser.networkPolicy.ingress`/`egress`.

### PodDisruptionBudget отключены

Объектов группы `policy` в `tenant` тоже нет:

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

## Предпосылки

1. **ArgoCD** установлен в кластере.
2. В ArgoCD зарегистрирован публичный helm-репозиторий JupyterHub
   (для ArgoCD CLI в Docker — см. `deploy/core/DEPLOYMENT.md`):
   ```bash
   argocd repo add https://hub.jupyter.org/helm-chart --type helm --name jupyterhub
   ```
3. **(Обязательно при приватных образах)** в namespace создан imagePullSecret,
   имя задаётся через `common.imagePullSecret` (в `values.local.yaml` —
   `regcred`), например:
   ```bash
   kubectl -n tenant create secret docker-registry regcred \
     --docker-server=registry.gitflic.ru --docker-username=<login> --docker-password=<token>
   ```

   > Сделайте это **до первого синка**. Шаблон `imagePullSecrets` ссылается на
   > секрет по имени, но не создаёт его: без `regcred` hook
   > `hook-image-puller` (sync-wave -5) не может скачать singleuser-образ,
   > падает в `Init:ImagePullBackOff`, и `Application jupyterhub` навсегда
   > остаётся `OutOfSync/Missing` с сообщением
   > `waiting for completion of hook apps/DaemonSet/hook-image-puller`.
   > Лечение постфактум: создать секрет и удалить поды-puller
   > (`kubectl -n tenant delete pod -l component=image-puller`), ArgoCD сам
   > повторит hook.

## Установка

```bash
# 1. Оверлей с реальными значениями (НЕ коммитить)
cp deploy/tenant/values.example.yaml deploy/tenant/values.local.yaml
$EDITOR deploy/tenant/values.local.yaml   # proxySecretToken

# 2. Проверка
helm lint deploy/tenant
helm template deploy/tenant -f deploy/tenant/values.local.yaml

# 3. Применить (создаст Namespace, AppProject, Application jupyterhub)
helm template deploy/tenant -f deploy/tenant/values.local.yaml | kubectl apply -f -
```

## Проверка после синка

```bash
kubectl -n tenant get pods
kubectl -n tenant get svc jupyterhub-proxy-public
argocd app list | grep -E 'tenant|jupyter'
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
# git-репозиторий, где лежит umbrella (предположим, уже добавлен; иначе — по HTTPS с кредами)
argocd repo add https://gitflic.ru/project/kmor76/platform.git --name platform
```

**2. Создать root-приложение** (путь `deploy/tenant`, тип helm определяется
автоматически). Секреты (`values.local.yaml`) передаём через `--values-literal-file`:

```bash
argocd app create tenant-umbrella \
  --repo https://gitflic.ru/project/kmor76/platform.git \
  --path deploy/tenant \
  --project default \
  --dest-server https://kubernetes.default.svc \
  --dest-namespace argocd \
  --revision master \
  --sync-policy automated --auto-prune --self-heal \
  --values-literal-file /work/deploy/tenant/values.local.yaml
```

> Флаг `--type` в CLI v3.x не нужен — тип helm определяется автоматически.
> `--values-literal-file` кладёт весь `values.local.yaml` в
> `spec.source.helm.valuesObject` (секреты попадают в приложение). Альтернатива —
> `--helm-set common.jupyterhub.proxySecretToken=...`, если не хотите передавать
> весь файл.

**3. Sync и проверка:**

```bash
argocd app sync tenant-umbrella   # создаст Namespace, AppProject, Application jupyterhub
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

## Устранение неполадок

- **`additional properties 'auth' not allowed` / `'storageClass' not allowed`** —
  версии jupyterhub 4.4+ валидируют values по схеме: нет топ-левел `auth`
  (используйте `hub.config.JupyterHub.authenticator_class`) и `storageClass`
  кладётся в `singleuser.storage.dynamic.storageClass`. Чарт в этом репозитории
  уже соответствует схеме.
- **`resource ClusterRole is not permitted in project tenant`** — чарт jupyterhub
  создаёт cluster-scoped RBAC; в `templates/project.yaml` уже разрешены
  `ClusterRole`/`ClusterRoleBinding` в `clusterResourceWhitelist`.
- **Зависшая операция sync** — если после правки AppProject операция продолжает
  показывать старую ошибку (retry), отмените её и запустите sync заново:
  ```bash
  argocd app terminate-op jupyterhub
  argocd app sync jupyterhub
  ```
- **`500 Internal Server Error` / «Redirect loop detected. Notebook has jupyterhub
  X, but the Hub expects Y»** — singleuser-образ должен содержать ТУ ЖЕ версию
  jupyterhub, что hub-образ. `k8s-hub:4.3.5` собирает jupyterhub 5.4.6;
  `singleuser-pyspark-iceberg:0.2.0` собран на базе
  `k8s-singleuser-sample:4.3.5` и совместим. При смене версии чарта
  пересоберите образ (см. раздел выше). Чтобы вернуть базовый notebook —
  выровняйте hub на совместимую версию и уберите override `singleuser.image`.
- **`OutOfSync` без видимых изменений** — проверьте, что
  `common.jupyterhub.proxySecretToken` задан: при пустом значении чарт
  генерирует новый токен при каждом рендере.

## Как добавить ещё один Helm-чарт в umbrella

Паттерн тот же, что в `deploy/core` (подробнее — `deploy/README.md`,
раздел «Как добавить ещё один Helm-чарт»):

1. Положите default `values.yaml` нового чарта в `values/<chart>.yaml`
   (структура — как у чарта), подставьте общие значения ссылками на
   `common.*`.
2. Добавьте секцию-оверлей в `values.yaml` (`<chart>: { values: {} }`).
3. Создайте `templates/<chart>-app.yaml` по образцу `jupyterhub-app.yaml`:
   `repoURL`/`chart`/`targetRevision`/`releaseName`/`syncPolicy` — константами,
   `values` — `include "argocd.childValues"` (обёртка — в `_helpers.tpl`).
4. `templates/project.yaml`: `sourceRepos` уже `"*"`; при необходимости
   разрешите cluster-ресурсы в `clusterResourceWhitelist`.
5. Добавьте чарт в `scripts/sync-child-values.sh` (ветка `case` с его
   репозиторием).

> Подсказка: для чартов с cluster-ресурсами (CRD/операторы) добавляйте их в
> `spec.clusterResourceWhitelist` проекта, как это сделано в
> `deploy/core/templates/project.yaml`.
