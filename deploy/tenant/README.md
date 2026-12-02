# argocd-tenant

Umbrella-чарт (app-of-apps) для **ArgoCD**: разворачивает **JupyterHub**
(интерактивные ноутбуки) в tenant-неймспейсе.

| Приложение | Источник | Версия |
|---|---|---|
| `jupyterhub` | `https://hub.jupyter.org/helm-chart` (chart `jupyterhub`) | `4.4.5` |

Что рендерит чарт:

- `Namespace` (по умолчанию `tenant`);
- `AppProject` `tenant` (разрешённые источники и destination);
- `Application jupyterhub` (sync-wave 1) с автоматическим синком
  (`prune`, `selfHeal`).

> StarRocks НЕ входит в этот umbrella. Если понадобится — добавьте его
> по образцу «как добавить чарт» ниже.

## Общие переменные

Блок `common.*` в `values.yaml` — единый источник. Из него шаблон
`templates/_helpers.tpl` собирает `helm.values` приложения:

- `common.namespace`, `common.project`;
- `common.storageClass`, `common.imagePullSecret`;
- `common.jupyterhub.proxySecretToken` — обязательный секрет JupyterHub.

Секреты (`proxySecretToken`) в git не хранятся — задаются оверлеем
`values.local.yaml` (см. `values.example.yaml`).

## Spark-on-Kubernetes: RBAC и сеть

Чтобы из ноутбука можно было запускать Spark в режиме `master=k8s://`
(драйвер в поде ноутбука, экзекьюторы — отдельные поды), чарт дополнительно
создаёт `templates/spark-rbac.yaml` (ServiceAccount `spark` + Role/RoleBinding
`spark-driver` в рамках namespace) и включает в `singleuser`:

- `serviceAccountName: spark` и `KubeSpawner.automount_service_account_token: true`
  — иначе токен SA в под ноутбука не монтируется (kubespawner по умолчанию его
  не монтирует) и Spark не сможет создавать поды;
- `networkPolicy.ingress` на порты `7078/7079/4040` — экзекьюторы должны
  входящими подключиться к драйверу; штатное правило чарта разрешает только
  порт `8888`.

Пример — `images/singleuser-pyspark-iceberg/examples/iceberg-rest-k8s.ipynb`.

## Предпосылки

1. **ArgoCD** установлен в кластере.
2. В ArgoCD зарегистрирован публичный helm-репозиторий JupyterHub
   (для ArgoCD CLI в Docker — см. `deploy/core/DEPLOYMENT.md`):
   ```bash
   argocd repo add https://hub.jupyter.org/helm-chart --type helm --name jupyterhub
   ```
3. (Необязательно) в namespace создан imagePullSecret, если образы приватные;
   имя задаётся через `common.imagePullSecret`.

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
# gitflick.ru, а не gitflic.ru: gitflic.ru отдаёт 302, git теряет креды
argocd repo add https://gitflick.ru/project/kmor76/platform.git --name platform
```

**2. Создать root-приложение** (путь `deploy/tenant`, тип helm определяется
автоматически). Секреты (`values.local.yaml`) передаём через `--values-literal-file`:

```bash
# Важно: --revision должен указывать на ветку, где лежит deploy/tenant
argocd app create tenant-umbrella \
  --repo https://gitflick.ru/project/kmor76/platform.git \
  --path deploy/tenant \
  --project default \
  --dest-server https://kubernetes.default.svc \
  --dest-namespace argocd \
  --revision feat/tenant-umbrella \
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

## Устранение неполадок

- **`additional properties 'auth' not allowed` / `'storageClass' not allowed`** —
  свежие версии jupyterhub (4.4.x) валидируют values по схеме: нет топ-левел `auth`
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
  jupyterhub, что hub-образ. `k8s-hub:4.4.5` собирает jupyterhub 5.5.5, а обычные
  `jupyter/base-notebook` несут jupyterhub 4.x → конфликт. По умолчанию в чарте
  `singleuser.image` = `quay.io/jupyterhub/k8s-singleuser-sample:4.4.5`
  (совместимый). Чтобы вернуть базовый notebook — выровняйте hub на совместимую
  версию (например `hub.image.tag` в 4.x) и уберите override `singleuser.image`.

## Как добавить ещё один Helm-чарт в umbrella

Проще всего повторить паттерн из `deploy/README.md` (раздел «Как добавить ещё
один Helm-чарт»). Коротко:

1. Добавьте источник в `values.yaml` (например `starrocks: { repoURL: ...,
   chart: ..., targetRevision: ... }`).
2. Соберите его `helm.values` из `common.*` в `_helpers.tpl`.
3. Создайте `templates/<name>-app.yaml` по образцу `jupyterhub-app.yaml`
   (в т.ч. `sync-wave: "2"`, чтобы он шёл после JupyterHub).
4. Разрешите источник в `templates/project.yaml` → `spec.sourceRepos` и
   при необходимости cluster-ресурсы в `clusterResourceWhitelist`.

> Подсказка: для чартов с cluster-ресурсами (CRD/операторы) добавляйте их в
> `spec.clusterResourceWhitelist` проекта, как это сделано в
> `deploy/core/templates/project.yaml`.