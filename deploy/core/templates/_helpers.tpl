{{/*
Имя экземпляра core: namespace дочерних чартов, имя AppProject, префикс
Application/release'ов и публичных Ingress-хостов.

Одно значение делает экземпляр самодостаточным: второй core-umbrella с
common.name=core2 не пересекается с первым ни именами объектов, ни хостами.

Валидация: DNS-label (это имя namespace) и максимум 24 символа. Ограничение
длины — чтобы "<name>-<chart>" (label Service/DNS ≤63 символов) и
"<name>-<chart>.<name>.svc.cluster.local" (FQDN ≤253) оставались валидными для
самого длинного суффикса (keycloak-postgresql) и чтобы имена не расползались.
*/}}
{{- define "core.name" -}}
{{- $name := required "common.name is required (e.g. core)" .Values.common.name -}}
{{- if not (regexMatch "^[a-z]([-a-z0-9]{0,22}[a-z0-9])?$" $name) -}}
{{- fail (printf "common.name %q must be a lowercase DNS label of at most 24 characters ([a-z0-9-], start with a letter)" $name) -}}
{{- end -}}
{{- $name -}}
{{- end }}

{{/*
Имя объекта с префиксом экземпляра: "<name>-<suffix>".
Аргументы: list <ctx> <suffix>.
Пример: (list . "keycloak") -> "core2-keycloak".
*/}}
{{- define "core.prefixed" -}}
{{- $ctx := index . 0 -}}
{{- $suffix := index . 1 -}}
{{- printf "%s-%s" (include "core.name" $ctx) $suffix | trunc 53 | trimSuffix "-" -}}
{{- end }}

{{/*
Публичный хост сервиса экземпляра.

Порядок: явный override (<service>Host в common.hosts) -> "<name>-<service>.<common.domain>"
-> пустая строка (публикация выключена). Аргументы: list <ctx> <service>.
Пример: (list . "iceberg") -> "core2-iceberg.89.169.130.142.nip.io".
*/}}
{{- define "core.host" -}}
{{- $ctx := index . 0 -}}
{{- $service := index . 1 -}}
{{- $hosts := $ctx.Values.common.hosts | default dict -}}
{{- $override := index $hosts (printf "%sHost" $service) -}}
{{- $domain := $ctx.Values.common.domain | default "" -}}
{{- if $override -}}
{{- $override -}}
{{- else if $domain -}}
{{- printf "%s-%s.%s" (include "core.name" $ctx) $service $domain -}}
{{- end -}}
{{- end }}

{{/* Публичные хосты конкретных сервисов. */}}
{{- define "core.demoHost" -}}{{ include "core.host" (list . "demo") }}{{- end }}
{{- define "core.keycloakHost" -}}{{ include "core.host" (list . "keycloak") }}{{- end }}
{{- define "core.icebergHost" -}}{{ include "core.host" (list . "iceberg") }}{{- end }}

{{/*
Внутренние ClusterIP-DNS экземпляра:
  "<name>-<service>.<name>.svc.cluster.local".
Аргументы: list <ctx> <service>. Пример: (list . "opa").
*/}}
{{- define "core.svc" -}}
{{- $ctx := index . 0 -}}
{{- $service := index . 1 -}}
{{- printf "%s.%s.svc.cluster.local" (include "core.prefixed" (list $ctx $service)) (include "core.name" $ctx) -}}
{{- end }}

{{/*
S3-эндпоинт warehouse: common.s3.endpoint (внешний S3) или
"http://<name>-seaweedfs-s3:8333" (SeaweedFS этого экземпляра).
*/}}
{{- define "core.s3Endpoint" -}}
{{- $endpoint := .Values.common.s3.endpoint | default "" -}}
{{- if $endpoint -}}
{{- $endpoint -}}
{{- else -}}
{{- printf "http://%s:8333" (include "core.prefixed" (list . "seaweedfs-s3")) -}}
{{- end -}}
{{- end }}

{{/* Namespace, где создаются объекты ArgoCD (Application/AppProject). */}}
{{- define "argocd.controlNamespace" -}}
{{- default "argocd" .Values.argocd.namespace -}}
{{- end }}

{{/*
Универсальный сборщик helm.values дочернего чарта.

Аргументы (dict):
  file      — путь к values-файлу дочернего чарта внутри umbrella-чарта
              (например "values/seaweedfs.yaml");
  app       — имя секции .Values с метаданными и оверлеем чарта
              (например "seaweedfs");
  ctx       — корневой контекст umbrella-чарта (.).

Файл values/<chart>.yaml — полная копия default values.yaml дочернего чарта,
поэтому его структура совпадает с чартом. Файл прогоняется через `tpl` в
контексте umbrella-чарта: так общие значения подставляются из `common.*`
без дублирования и без кода-маппинга по путям дочернего чарта.

Поверх отрендеренного файла накладывается оверлей <app>.values
(mergeOverwrite): секреты и точечные правки из live/<name>/values.local.yaml.
Внимание: списки mergeOverwrite заменяет целиком, не поэлементно.
*/}}
{{- define "argocd.childValues" -}}
{{- $ctx := .ctx -}}
{{- /* Секции <app>.values может не быть в values.yaml — тогда оверлея нет. */ -}}
{{- $app := default dict (index $ctx.Values .app) -}}
{{- $rendered := tpl ($ctx.Files.Get .file) $ctx -}}
{{- $values := fromYaml $rendered -}}
{{- if not $values -}}
{{- fail (printf "argocd.childValues: %s is empty or invalid YAML" .file) -}}
{{- end -}}
{{- with $app.values -}}
{{- $values = mergeOverwrite $values . -}}
{{- end -}}
{{- toYaml $values -}}
{{- end }}

{{/*
Общие helm.values для приложения iceberg-metastore (OCI-чарт GHCR).
Источник — values/iceberg-metastore.yaml, оверлей — icebergMetastore.values.
*/}}
{{- define "argocd.iceberg-metastore.values" -}}
{{- include "argocd.childValues" (dict "file" "values/iceberg-metastore.yaml" "app" "icebergMetastore" "ctx" .) -}}
{{- end }}

{{/*
Общие helm.values для приложения seaweedfs (S3-совместимый warehouse).
Источник — values/seaweedfs.yaml, оверлей — seaweedfs.values.
*/}}
{{- define "argocd.seaweedfs.values" -}}
{{- include "argocd.childValues" (dict "file" "values/seaweedfs.yaml" "app" "seaweedfs" "ctx" .) -}}
{{- end }}

{{/*
Общие helm.values для приложения openldap (openldap-stack-ha).
Источник — values/openldap.yaml, оверлей — openldap.values.
*/}}
{{- define "argocd.openldap.values" -}}
{{- include "argocd.childValues" (dict "file" "values/openldap.yaml" "app" "openldap" "ctx" .) -}}
{{- end }}

{{/*
Общие helm.values для приложения keycloak-postgresql (groundhog2k/postgres).
Источник — values/keycloak-postgresql.yaml, оверлей — keycloakPostgresql.values.
*/}}
{{- define "argocd.keycloak-postgresql.values" -}}
{{- include "argocd.childValues" (dict "file" "values/keycloak-postgresql.yaml" "app" "keycloakPostgresql" "ctx" .) -}}
{{- end }}

{{/*
Общие helm.values для приложения keycloak (chart keycloakx).
Источник — values/keycloak.yaml, оверлей — keycloak.values.
*/}}
{{- define "argocd.keycloak.values" -}}
{{- include "argocd.childValues" (dict "file" "values/keycloak.yaml" "app" "keycloak" "ctx" .) -}}
{{- end }}

{{/*
Общие helm.values для приложения oauth2-proxy (OIDC-gateway, forward-auth
для ingress-nginx).
Источник — values/oauth2-proxy.yaml, оверлей — gateway.values.
*/}}
{{- define "argocd.oauth2-proxy.values" -}}
{{- include "argocd.childValues" (dict "file" "values/oauth2-proxy.yaml" "app" "gateway" "ctx" .) -}}
{{- end }}

{{/*
Общие helm.values для приложения apisix (gateway перед iceberg-metastore).
Источник — values/apisix.yaml, оверлей — apisix.values.
*/}}
{{- define "argocd.apisix.values" -}}
{{- include "argocd.childValues" (dict "file" "values/apisix.yaml" "app" "apisix" "ctx" .) -}}
{{- end }}
