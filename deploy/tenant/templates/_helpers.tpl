{{/* Namespace, где создаются объекты ArgoCD (Application/AppProject). */}}
{{- define "argocd.tenant.controlNamespace" -}}
{{- default "argocd" .Values.argocd.namespace -}}
{{- end }}

{{/*
Общие helm.values для приложения jupyterhub.
Базовые (секреты/общие) собираются из common.*:
  - proxy.secretToken
  - singleuser.storage.storageClass (из common.storageClass)
  - imagePullSecrets (если задан common.imagePullSecret)
Доп. значения .Values.jupyterHub.values накладываются ПОВЕРХ (mergeOverwrite),
чтобы их можно было править в одном месте.
*/}}
{{- define "argocd.tenant.jupyterhub.values" -}}
{{- $common := .Values.common -}}
{{- $jh := .Values.jupyterHub -}}
{{- $storage := dict -}}
{{- if $common.storageClass }}
{{- $storage = mergeOverwrite $storage (dict "dynamic" (dict "storageClass" $common.storageClass)) }}
{{- end }}
{{- $yaml := dict
  "proxy" (dict
    "secretToken" $common.jupyterhub.proxySecretToken
  )
  "singleuser" (dict "storage" $storage)
-}}
{{- if $common.imagePullSecret }}
{{- $yaml = mergeOverwrite $yaml (dict "imagePullSecrets" (list (dict "name" $common.imagePullSecret))) }}
{{- end }}
{{- if $jh.values }}
{{- $yaml = mergeOverwrite $yaml $jh.values }}
{{- end }}
{{- toYaml $yaml -}}
{{- end }}