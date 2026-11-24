# deploy — развёртывание через ArgoCD

В этой папке лежит **umbrella-чарт (app-of-apps)** `argocd/`, с помощью
которого ArgoCD разворачивает в Kubernetes:

- **Apache Iceberg REST metastore** — из Helm-чарта, опубликованного в
  OCI-реестре GitFlic
  (`oci://registry.gitflic.ru/helm/project/kmor76/iceberg-metastore-ci/iceberg-metastore`);
- **SeaweedFS** — S3-совместимый warehouse из публичного Helm-репозитория
  (`https://seaweedfs.github.io/seaweedfs/helm`).

Ниже описано: как устроен umbrella-чарт, как менять значения и как добавить
в него ещё один Helm-чарт.

---

## 1. Механизм работы umbrella-чарта

### Идея app-of-apps

Umbrella-чарт — это Helm-чарт, который **не разворачивает сами приложения**,
а генерирует **ArgoCD Application** для каждого чарта. ArgoCD видит эти
Application как свои объекты и уже сам синкает (скачивает и применяет)
целевые Helm-чарты.

```
deploy/argocd/ (Helm chart)
  │  helm template -> YAML
  ▼
Namespace (iceberg) ─── AppProject (iceberg)
      │                        │  разрешает источники и namespace
      ▼                        ▼
┌──────────────────────────┐   ┌──────────────────────────┐
│ Application seaweedfs   │   │ Application iceberg-metastore │
│ source:                 │   │ source:                  │
│   repoURL: helm-repo    │   │   repoURL: oci://.../iceberg-metastore │
│   chart: seaweedfs      │   │   chart: iceberg-metastore │
│   targetRevision: 4.53.0│   │   targetRevision: 0.1.1    │
│   helm.values: из common.*│ │   helm.values: из common.*  │
└──────────────────────────┘   └──────────────────────────┘
        │                                │
        ▼ sync-wave 1                   ▼ sync-wave 2
   SeaweedFS (master/volume/filer/s3)   Iceberg REST + PostgreSQL
```

### Что именно рендерит чарт (`argocd/templates/`)

| Файл | Что создаёт |
|---|---|
| `namespace.yaml` | Namespace (по умолчанию `iceberg`) |
| `project.yaml` | `AppProject` — разрешённые источники (`sourceRepos`) и destination (`namespace`) |
| `seaweedfs-app.yaml` | `Application seaweedfs`, sync-wave `1` |
| `iceberg-metastore-app.yaml` | `Application iceberg-metastore`, sync-wave `2` |

### Общие переменные и «два чарта ссылаются на общие переменные»

Все общие настройки определены **один раз** в `common.*` в
`argocd/values.yaml`:

```yaml
common:
  namespace: iceberg
  imagePullSecret: regcred
  s3:
    accessKey: ...        # используется И SeaweedFS, И Iceberg
    secretKey: ...
    bucket: lakehouse     # SeaweedFS: s3.createBuckets; Iceberg: s3://<bucket>/warehouse
    region: us-east-1
    endpoint: http://seaweedfs-s3:8333
  postgres: ...
  seaweedfsStorage: ...
```

Шаблон `argocd/templates/_helpers.tpl` собирает **`helm.values` каждого
Application** из этого блока:

- `argocd.iceberg-metastore.values` → значения iceberg-чарта
  (`catalog.s3.*`, `catalog.warehouse`, `catalog.jdbc.*`, `postgres.enabled`,
  `imagePullSecrets`, `image`);
- `argocd.seaweedfs.values` → значения seaweedfs-чарта
  (`s3.enabled`, `s3.credentials.admin` = общий ключ, `s3.createBuckets`,
  PVC master/volume/filer, `global.imagePullSecrets`).

Так один источник значений (`common.*`) автоматически попадает в оба чарта —
менять приходится одно место.

### Ключевые поля Application

```yaml
spec:
  project: iceberg                 # AppProject (разрешение)
  source:
    repoURL: <helm-repo или OCI-путь>
    chart: <имя чарта>             # обязательно и для OCI (валидация ArgoCD)
    targetRevision: <версия>
    helm:
      releaseName: ...
      values: |...                  # собранные из common.*
  destination:
    server: https://kubernetes.default.svc
    namespace: iceberg
  syncPolicy:
    automated: { prune: true, selfHeal: true }
    syncOptions: [CreateNamespace=true, ServerSideApply=true]
```

**Важно про OCI (ArgoCD v3.x):** для чартов из OCI-реестра `repoURL` должен
указывать на **полный путь чарта** (например
`oci://registry.gitflic.ru/helm/project/kmor76/iceberg-metastore-ci/iceberg-metastore`),
а поле `chart` всё равно обязательно. Этот же URL должен быть зарегистрирован
в ArgoCD как репозиторий (type `helm`, `enableOCI: "true"`, креды при
приватном реестре).

### Порядок синка

sync-wave: **seaweedfs = 1 → iceberg-metastore = 2**. Сначала поднимается
S3-шлюз SeaweedFS, затем метастор, которому нужен `catalog.s3.endpoint`.

---

## 2. Процесс изменения values

### 2.1. Где какие значения лежат

| Значение | Где править |
|---|---|
| Namespace, storageClass, imagePullSecret | `common.*` в `argocd/values.yaml` |
| S3-ключи, pg-пароль (секреты) | **`argocd/values.local.yaml`** (не в git) |
| Версии чартов, releaseName, image тега | `icebergMetastore.*`, `seaweedfs.*` |
| Доп. параметры конкретного чарта | `icebergMetastore.values`, `seaweedfs.values` |
| PVC-размеры SeaweedFS | `common.seaweedfsStorage.*` |

### 2.2. Стандартный цикл изменения

```bash
cd deploy/argocd

# 1. Правьте values.yaml (общие/не-секретные) или values.local.yaml (секреты)
$EDITOR values.yaml
$EDITOR values.local.yaml

# 2. Локальная проверка (без кластера)
helm lint .
helm template . -f values.local.yaml > /tmp/umbrella.yaml

# 3. Применение в кластер
helm template . -f values.local.yaml | kubectl apply -f -
```

После `kubectl apply` ArgoCD сам заметит изменение `Application`/`AppProject`
и пересинкает приложения (`automated.selfHeal`). Никаких ручных
`argocd app sync` обычно не требуется.

### 2.3. Как поменять версию чарта или образ

Например, обновить iceberg-чарт до `0.2.0`:

```yaml
icebergMetastore:
  repoURL: oci://registry.gitflic.ru/helm/project/kmor76/iceberg-metastore-ci/iceberg-metastore
  chart: iceberg-metastore
  targetRevision: 0.2.0          # <-- новая версия
```

Если в новой версии меняется образ (например `image.tag: 1.13.0`) — тоже
здесь, в `icebergMetastore.image.tag`.

Для SeaweedFS:

```yaml
seaweedfs:
  targetRevision: 4.54.0          # когда появится образ 4.54 на Docker Hub
```

### 2.4. Как поменять бакет/ключи

```yaml
common:
  s3:
    bucket: my-warehouse          # новый бакет (SeaweedFS создаст его)
    accessKey: ...                # одинаковый для обоих чартов
    secretKey: ...
```

Менять **в одном месте** — оба чарта подхватят.

### 2.5. Разворачивание из свежего клона

```bash
cp deploy/argocd/values.example.yaml deploy/argocd/values.local.yaml
$EDITOR deploy/argocd/values.local.yaml   # ключи S3, пароль postgres

helm template deploy/argocd -f deploy/argocd/values.local.yaml | kubectl apply -f -
```

Предпосылки в кластере (ArgoCD, зарегистрированные репозитории, Secret
`regcred`) описаны в `deploy/argocd/README.md`.

---

## 3. Как добавить ещё один Helm-чарт в umbrella

Добавление нового чарта — например `my-service` из репозитория
`https://charts.example.com` — состоит из 4 шагов.

### Шаг 1. Добавить источник в `argocd/values.yaml`

```yaml
# под секцией seaweedfs:
myService:
  repoURL: https://charts.example.com
  chart: my-service
  targetRevision: 1.2.3
  releaseName: my-service
  # Доп. значения чарта (накладываются поверх собранных в шаге 2):
  values: {}
```

### Шаг 2. Собрать его values из общих переменных в `_helpers.tpl`

Добавьте шаблон, который из `common.*` соберёт `helm.values` нового чарта:

```yaml
{{- define "argocd.my-service.values" -}}
{{- $common := .Values.common -}}
{{- $ms := .Values.myService -}}
{{- $yaml := dict
  "namespace" $common.namespace
  "s3" (dict
    "endpoint" $common.s3.endpoint
    "accessKeyId" $common.s3.accessKey
    "secretAccessKey" $common.s3.secretKey
  )
-}}
{{- if $ms.values }}
{{- $yaml = mergeOverwrite $yaml $ms.values }}
{{- end }}
{{- toYaml $yaml -}}
{{- end }}
```

> Если чарту нужны совсем свои секреты — заведите под них ключи в
> `values.yaml`/`values.local.yaml` и используйте их здесь же.

### Шаг 3. Создать `argocd/templates/my-service-app.yaml`

Скопируйте по образцу `seaweedfs-app.yaml` и укажите источник и values:

```yaml
apiVersion: argoproj.io/v1alpha1
kind: Application
metadata:
  name: my-service
  namespace: {{ include "argocd.controlNamespace" . }}
  annotations:
    argocd.argoproj.io/sync-wave: "3"   # после seaweedfs и iceberg
  finalizers:
    - resources-finalizer.argoproj.io
spec:
  project: {{ .Values.common.project }}
  source:
    repoURL: {{ .Values.myService.repoURL }}
    chart: {{ .Values.myService.chart }}
    targetRevision: {{ .Values.myService.targetRevision }}
    helm:
      releaseName: {{ .Values.myService.releaseName }}
      values: |-
{{ include "argocd.my-service.values" . | indent 8 }}
  destination:
    server: https://kubernetes.default.svc
    namespace: {{ .Values.common.namespace }}
  syncPolicy:
    automated:
      prune: {{ .Values.syncPolicy.automated.prune }}
      selfHeal: {{ .Values.syncPolicy.automated.selfHeal }}
    syncOptions:
      {{- toYaml .Values.syncPolicy.syncOptions | nindent 6 }}
    {{- with .Values.syncPolicy.retry }}
    retry:
      {{- toYaml . | nindent 6 }}
    {{- end }}
```

### Шаг 4. Проверить/дополнить `AppProject`

- **Источник** чарта должен быть разрешён в `AppProject`:
  `project.yaml` → `spec.sourceRepos` → добавьте
  `https://charts.example.com`.
- **Cluster-ресурсы**: если чарт создаёт ClusterRole/ClusterRoleBinding и т.п.,
  добавьте их в `spec.clusterResourceWhitelist` (как сделано для seaweedfs).
- Если чарт деплоится в другой namespace — добавьте destination в проект и
  поправьте `destination.namespace` в шаблоне.

### Шаг 5. Проверка и применение

```bash
helm lint deploy/argocd
helm template deploy/argocd -f deploy/argocd/values.local.yaml | kubectl apply -f -
```

После этого в ArgoCD появится новое приложение, которое синканет
`my-service` автоматически.
