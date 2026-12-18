# live — конфигурации инстансов

Здесь лежат **оверлеи конкретных инстансов** платформы. Код чартов остаётся в
`deploy/core` и `deploy/tenant` и не знает, сколько инстансов развёрнуто;
каждый инстанс — отдельная папка в `live/`.

```
live/
├── core/
│   ├── values.local.yaml      # инстанс core  (namespace/хосты core)
│   └── users/                 # PlatformUser этого core
│       ├── kustomization.yaml
│       └── kmorkmor.yaml
└── tenant/
    └── values.local.yaml      # инстанс tenant (namespace/хост tenant)
```

## Конвенция

- **Папка = инстанс.** Имя папки совпадает с `common.name` в её
  `values.local.yaml`. `common.name` задаёт namespace, имя `AppProject`,
  префикс `Application`/release'ов и публичных хостов, поэтому имя папки
  однозначно идентифицирует инстанс в кластере.
- **Один файл на инстанс** — `values.local.yaml`. Остальные файлы
  (`values.yaml`, `values/<chart>.yaml`) — общие для чарта и лежат в `deploy/`.
- **Пользователи core — в его папке.** `live/<core>/users/` — kustomize-каталог
  с `PlatformUser`; Application `<core>-users` синкает его в namespace
  `<core>-users` (см. `deploy/users/README.md`). У tenant такой папки нет:
  пользователи заводятся в core, а членство в тенантах задаётся в
  `spec.memberships`.
- **Секреты — в этих же файлах.** Dev-стенд коммитится в git вместе с
  секретами (S3-ключи, пароли PostgreSQL/OpenLDAP/Keycloak, OIDC clientSecret и
  cookieSecret тенанта, токены JupyterHub). Для
  реального контура так делать нельзя: используйте отдельный приватный
  репозиторий, SealedSecrets/External Secrets или
  `argocd app set --helm-set ...`.
- Файлы `values.example.yaml` в чартах — шаблоны формата, а не конфигурация
  инстанса. Копируйте их в `live/<имя>/values.local.yaml`.

## Как развернуть инстанс

Команды выполняются **из корня репозитория** (важно для
`--values-literal-file` и относительных путей).

```bash
# 1. Проверка рендера (без кластера)
helm lint deploy/core
helm template deploy/core -f live/core/values.local.yaml > /tmp/umbrella.yaml

# 2. Применение вручную
helm template deploy/core -f live/core/values.local.yaml | kubectl apply -f -

# 3. Или как root-приложение ArgoCD (app-of-apps)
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

Для tenant — то же самое с `deploy/tenant` и `live/tenant/values.local.yaml`
(root-приложение `tenant-umbrella`).

> `--values-literal-file` кладёт содержимое файла в
> `spec.source.helm.valuesObject` root-приложения — это **снимок** на момент
> `argocd app create`. После правки `values.local.yaml` обновите снимок:
>
> ```bash
> argocd app set core-umbrella --values-literal-file live/core/values.local.yaml
> argocd app sync core-umbrella
> ```
>
> Подробности — `deploy/core/DEPLOYMENT.md`, раздел «Вариант B».

## Как добавить ещё один инстанс

```bash
mkdir -p live/core2/users
cp live/core/values.local.yaml live/core2/values.local.yaml
$EDITOR live/core2/values.local.yaml
#   common.name: core2
#   common.domain: <свой домен/IP>.nip.io
#   секреты: свои (не переиспользуйте пароли и ключи первого инстанса)

# Папка PlatformUser нового core. Пустой kustomization допустим: Application
# <core2>-users синкается без ресурсов, пока пользователей нет.
cat > live/core2/users/kustomization.yaml <<'EOF'
apiVersion: kustomize.config.k8s.io/v1beta1
kind: Kustomization
resources: []
EOF

helm template deploy/core -f live/core2/values.local.yaml > /dev/null
kubectl kustomize live/core2/users > /dev/null

argocd app create core2-umbrella \
  --repo git@github.com:kmor76/platform.git \
  --path deploy/core --revision master \
  --project default \
  --dest-server https://kubernetes.default.svc --dest-namespace argocd \
  --sync-policy automated --auto-prune --self-heal \
  --set-finalizer \
  --values-literal-file live/core2/values.local.yaml
```

Имена `common.name` должны быть уникальны в кластере: два инстанса с одинаковым
именем столкнутся namespace'ами, `AppProject` и именами `Application`.
Второй tenant дополнительно привязывается к core через `common.platformCore`
(см. `deploy/tenant/values.yaml`).

`common.userOnboardingManager.users.path` оставьте пустым: Application
`<core2>-users` сам возьмёт `live/core2/users`. Явный путь нужен только если
несколько core синкают один общий каталог пользователей.

## Что где менять

| Задача | Файл |
|---|---|
| Имя инстанса, домен публичных хостов | `live/<имя>/values.local.yaml` → `common.name`, `common.domain` |
| Явные хосты (если есть настоящий DNS) | `live/<имя>/values.local.yaml` → `common.hosts.*` |
| Секреты S3 / PostgreSQL / LDAP / Keycloak | `live/<имя>/values.local.yaml` → `common.*` |
| Оверлеи дочерних чартов | `live/<имя>/values.local.yaml` → `<app>.values` |
| Пользователи core (`PlatformUser`) | `live/<имя>/users/<uid>.yaml` + `live/<имя>/users/kustomization.yaml` |
| Общие для всех инстансов values чарта | `deploy/core/values.yaml`, `deploy/core/values/<chart>.yaml` |
| Версии чартов, releaseName, syncPolicy | `deploy/core/templates/<chart>-app.yaml` |

Полное описание umbrella-чартов и процесса деплоя — `deploy/README.md`,
`deploy/core/DEPLOYMENT.md`, `deploy/tenant/README.md`.
