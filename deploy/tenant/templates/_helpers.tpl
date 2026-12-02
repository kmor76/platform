{{/* Namespace, где создаются объекты ArgoCD (Application/AppProject). */}}
{{- define "argocd.tenant.controlNamespace" -}}
{{- default "argocd" .Values.argocd.namespace -}}
{{- end }}

{{/*
Универсальный сборщик helm.values дочернего чарта (как в deploy/core).

Аргументы (dict):
  file      — путь к values-файлу дочернего чарта внутри umbrella-чарта
              (например "values/jupyterhub.yaml");
  app       — имя секции .Values с метаданными и оверлеем чарта
              (например "jupyterHub");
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
Общие helm.values для приложения jupyterhub (интерактивные ноутбуки).
Источник — values/jupyterhub.yaml, оверлей — jupyterHub.values.
*/}}
{{- define "argocd.jupyterhub.values" -}}
{{- include "argocd.childValues" (dict "file" "values/jupyterhub.yaml" "app" "jupyterHub" "ctx" .) -}}
{{- end }}
