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

## Предпосылки

1. **ArgoCD** установлен в кластере.
2. В ArgoCD зарегистрирован публичный helm-репозиторий JupyterHub
   (для ArgoCD CLI в Docker — см. `deploy/argocd/DEPLOYMENT.md`):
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
> `deploy/argocd/templates/project.yaml`.