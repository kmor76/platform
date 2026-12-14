# argocd-tenant

Umbrella-чарт (app-of-apps) для **ArgoCD**: разворачивает **JupyterHub**
(интерактивные ноутбуки) в namespace, имя которого задаётся `common.name`.

Чарт можно развернуть **несколько раз одновременно** в одном кластере:
`common.name` — это namespace, имя AppProject, префикс Application/release/
ресурсов, ClusterIP-DNS и публичного хоста `<name>-jupyter.<domain>`.
Второй экземпляр — это второй root-Application с другим `common.name`
(в т.ч. из другой ветки git, см. раздел «Несколько экземпляров»).

Values чарта jupyterhub лежат в **отдельном файле** и повторяют структуру
default `values.yaml` этого чарта. В общем `values.yaml` остались только
значения, влияющие на работу приложения (`common.*`) и оверлеи.
Всё, что управляет развёртыванием (источник, версия, releaseName,
`syncPolicy`), задано в манифесте `templates/jupyterhub-app.yaml`.

| Приложение | Источник | Версия | Values | Где задан источник |
|---|---|---|---|---|
| `jupyterhub` | `https://hub.jupyter.org/helm-chart` (chart `jupyterhub`) | `4.3.5` | `values/jupyterhub.yaml` | `templates/jupyterhub-app.yaml` |

Что рендерит чарт:

- `Namespace` `<name>` (по умолчанию `tenant`);
- `AppProject` `<name>` (разрешённые источники и destination; `sourceRepos: "*"`);
- `Application <name>-jupyterhub` (sync-wave 1) с автоматическим синком
  (`prune`, `selfHeal`);
- `ServiceAccount <name>-spark`, `Role`/`RoleBinding` `<name>-spark-driver` —
  RBAC для Spark-on-K8s (`templates/spark-rbac.yaml`);
- опционально `Ingress <name>-jupyterhub` при `common.ingress.enabled: true`.

> StarRocks НЕ входит в этот umbrella. Если понадобится — добавьте его
> по образцу «как добавить чарт» ниже.

## Структура

```
deploy/tenant/
  values.yaml                 # common.* + оверлеи (jupyterHub.values)
  values/jupyterhub.yaml      # копия default values.yaml чарта jupyterhub 4.3.5
  values.example.yaml         # шаблон для values.<name>.local.yaml (не коммитится)
  scripts/sync-child-values.sh# сверка values/<chart>.yaml с upstream
  templates/
    _helpers.tpl              # tenant.name/tenant.prefixed/tenant.host + childValues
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
| `common.name` | Namespace, AppProject, префикс `Application`/`releaseName`, `fullnameOverride` дочернего чарта, Spark RBAC, публичный хост |
| `common.domain` | домен публичного хоста `<name>-jupyter.<domain>` |
| `common.hosts.jupyterHost` | явный override публичного хоста (вместо `<name>-jupyter.<domain>`) |
| `common.ingress.enabled` | включить `Ingress` JupyterHub через ingress-nginx |
| `common.ingress.className` | `ingressClassName` (по умолчанию `nginx`) |
| `common.storageClass` | `singleuser.storage.dynamic.storageClass` (пусто → `null`, т.е. дефолтная) |
| `common.imagePullSecret` | top-level `imagePullSecrets` (пусто → `[]`) |
| `common.jupyterhub.proxySecretToken` | `proxy.secretToken` (обязателен) |

Секреты (`proxySecretToken`) в git не хранятся — задаются оверлеем
`values.<name>.local.yaml` (см. `values.example.yaml`). Токен обязателен: без
него чарт генерирует новый `randAlphaNum 64` при каждом рендере, и ArgoCD
вечно показывает OutOfSync. У каждого экземпляра должен быть свой токен.

Остальные настройки jupyterhub (образ, `defaultUrl`, `hub.config`,
`networkPolicy`, ресурсы, ingress…) задаются в `values/jupyterhub.yaml` на
путях самого чарта. Места, отличающиеся от upstream, помечены комментарием
`LOCAL:`. Разовые/секретные правки без коммита — оверлей `jupyterHub.values`.

## Именование экземпляра

`common.name` должен быть DNS-label ([a-z0-9-], начинается с буквы) длиной
до 24 символов. Из него получаются:

| Сущность | Имя |
|---|---|
| Namespace | `<name>` |
| AppProject | `<name>` |
| Application | `<name>-jupyterhub` |
| Helm release | `<name>-jupyterhub` |
| Hub Deployment/Service | `<name>-jupyterhub-hub` |
| Proxy Service | `<name>-jupyterhub-proxy-public` |
| user-scheduler ClusterRole/CRB | `<name>-jupyterhub-user-scheduler` |
| Spark ServiceAccount | `<name>-spark` |
| Spark Role/RoleBinding | `<name>-spark-driver` |
| Публичный хост | `<name>-jupyter.<common.domain>` |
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
IAM-группы/policy и Iceberg namespaces.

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

## Предпосылки

1. **ArgoCD** установлен в кластере.
2. В ArgoCD зарегистрирован публичный helm-репозиторий JupyterHub
   (для ArgoCD CLI в Docker — см. `deploy/core/DEPLOYMENT.md`):
   ```bash
   argocd repo add https://hub.jupyter.org/helm-chart --type helm --name jupyterhub
   ```
3. **(Обязательно при приватных образах)** в namespace экземпляра создан
   imagePullSecret, имя задаётся через `common.imagePullSecret` (в
   `values.<name>.local.yaml` — `regcred`), например:
   ```bash
   kubectl -n <name> create secret docker-registry regcred \
     --docker-server=registry.gitflic.ru --docker-username=<login> --docker-password=<token>
   ```

   > Сделайте это **до первого синка**. Шаблон `imagePullSecrets` ссылается на
   > секрет по имени, но не создаёт его: без `regcred` hook
   > `hook-image-puller` (sync-wave -5) не может скачать singleuser-образ,
   > падает в `Init:ImagePullBackOff`, и `Application <name>-jupyterhub`
   > навсегда остаётся `OutOfSync/Missing` с сообщением
   > `waiting for completion of hook apps/DaemonSet/<name>-jupyterhub-hook-image-puller`.
   > Лечение постфактум: создать секрет и удалить поды-puller
   > (`kubectl -n <name> delete pod -l component=image-puller`), ArgoCD сам
   > повторит hook.

4. Для публикации JupyterHub снаружи — установленный `ingress-nginx` и
   `common.domain` (или `common.hosts.jupyterHost`).

## Установка

```bash
# 1. Оверлей с реальными значениями (НЕ коммитить)
cp deploy/tenant/values.example.yaml deploy/tenant/values.tenant.local.yaml
$EDITOR deploy/tenant/values.tenant.local.yaml  # common.name, common.domain,
                                               # ingress, proxySecretToken

# 2. Проверка
helm lint deploy/tenant
helm template deploy/tenant -f deploy/tenant/values.tenant.local.yaml

# 3. Применить (создаст Namespace, AppProject, Application <name>-jupyterhub)
helm template deploy/tenant -f deploy/tenant/values.tenant.local.yaml | kubectl apply -f -
```

Публичный URL при включённом ingress:

```
http://<name>-jupyter.<common.domain>:30080/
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
argocd app list | grep <name>
```

Проверка URL:

```bash
curl -I http://<name>-jupyter.<common.domain>:30080/
```

## Несколько экземпляров

Каждый экземпляр — отдельный root-Application со своим `common.name` и своим
файлом `values.<name>.local.yaml`:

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
cp deploy/tenant/values.tenant.local.yaml deploy/tenant/values.tenant2.local.yaml
$EDITOR deploy/tenant/values.tenant2.local.yaml   # common.name: tenant2 (+ свои секреты)

argocd app create tenant2-umbrella \
  --repo https://gitflic.ru/project/kmor76/platform.git \
  --path deploy/tenant \
  --revision feat/my-branch \
  --project default \
  --dest-server https://kubernetes.default.svc \
  --dest-namespace argocd \
  --sync-policy automated --auto-prune --self-heal \
  --set-finalizer \
  --values-literal-file /work/deploy/tenant/values.tenant2.local.yaml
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
автоматически). Секреты (`values.<name>.local.yaml`) передаём через
`--values-literal-file`:

```bash
argocd app create tenant-umbrella \
  --repo https://gitflic.ru/project/kmor76/platform.git \
  --path deploy/tenant \
  --project default \
  --dest-server https://kubernetes.default.svc \
  --dest-namespace argocd \
  --revision master \
  --sync-policy automated --auto-prune --self-heal \
  --set-finalizer \
  --values-literal-file /work/deploy/tenant/values.tenant.local.yaml
```

> Флаг `--type` в CLI v3.x не нужен — тип helm определяется автоматически.
> `--values-literal-file` кладёт весь `values.<name>.local.yaml` в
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

# 2. Обновить values под новую схему:
#    common.namespace/common.project -> common.name (+ common.domain,
#    common.ingress.*); при необходимости переименовать values.local.yaml
#    в values.<name>.local.yaml.
$EDITOR deploy/tenant/values.tenant.local.yaml

# 3. Пересоздать root-app на новой версии чарта (см. раздел выше)
argocd app create tenant-umbrella ... --revision master
```

Если данные нужно сохранить — это ручная операция: удалить дочерние
Application с `--cascade=orphan`, затем пересоздать StatefulSet'ы/Deployment
с существующими PVC (имена PVC содержат namespace, но не release, поэтому
они переживут переименование, пока namespace не удалён).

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
kubectl -n argocd delete app <name>-jupyterhub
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
