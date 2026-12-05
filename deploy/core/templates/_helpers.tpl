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
(mergeOverwrite): секреты и точечные правки из values.local.yaml.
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
Общие helm.values для приложения iceberg-metastore (OCI-чарт GitFlic).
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
