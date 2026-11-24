{{/* Namespace, где создаются объекты ArgoCD (Application/AppProject). */}}
{{- define "argocd.controlNamespace" -}}
{{- default "argocd" .Values.argocd.namespace -}}
{{- end }}

{{/*
Общие helm.values для приложения iceberg-metastore (OCI-чарт GitFlic).
Все значения собираются из блока common.* — единый источник для обоих чартов.
Доп. значения .Values.icebergMetastore.values накладываются поверх (mergeOverwrite).
*/}}
{{- define "argocd.iceberg-metastore.values" -}}
{{- $common := .Values.common -}}
{{- $ic := .Values.icebergMetastore -}}
{{- $jdbcPassword := $common.postgres.password -}}
{{- $yaml := dict
  "image" (dict
    "repository" $ic.image.repository
    "tag" $ic.image.tag
    "pullPolicy" "IfNotPresent"
  )
  "imagePullSecrets" (list (dict "name" $common.imagePullSecret))
  "service" (dict "type" "ClusterIP" "port" 8181)
  "catalog" (dict
    "jdbc" (dict "port" 5432 "database" $common.postgres.database "user" $common.postgres.user "password" $jdbcPassword)
    "s3" (dict
      "endpoint" $common.s3.endpoint
      "accessKeyId" $common.s3.accessKey
      "secretAccessKey" $common.s3.secretKey
      "pathStyleAccess" true
      "region" $common.s3.region
    )
    "warehouse" (printf "s3://%s/warehouse" $common.s3.bucket)
  )
  "postgres" (dict
    "enabled" true
    "storage" (dict "size" $common.postgres.storageSize "storageClass" $common.storageClass)
  )
-}}
{{- if $ic.values }}
{{- $yaml = mergeOverwrite $yaml $ic.values }}
{{- end }}
{{- toYaml $yaml -}}
{{- end }}

{{/*
Общие helm.values для приложения seaweedfs (S3-совместимый warehouse).
Тоже собираются из common.* (S3-ключи, бакет, PVC, imagePullSecret).
Доп. значения .Values.seaweedfs.values накладываются поверх.
*/}}
{{- define "argocd.seaweedfs.values" -}}
{{- $common := .Values.common -}}
{{- $sw := .Values.seaweedfs -}}
{{- $yaml := dict
  "global" (dict
    "imagePullSecrets" (list (dict "name" $common.imagePullSecret))
  )
  "master" (dict
    "data" (dict "type" "persistentVolumeClaim" "size" $common.seaweedfsStorage.master "storageClass" $common.storageClass)
  )
  "volume" (dict
    "dataDirs" (list (dict
      "name" "data1"
      "type" "persistentVolumeClaim"
      "size" $common.seaweedfsStorage.volume
      "storageClass" $common.storageClass
      "maxVolumes" 32
    ))
  )
  "filer" (dict
    "data" (dict "type" "persistentVolumeClaim" "size" $common.seaweedfsStorage.filer "storageClass" $common.storageClass)
  )
  "s3" (dict
    "enabled" true
    "enableAuth" true
    "credentials" (dict
      "admin" (dict "accessKey" $common.s3.accessKey "secretKey" $common.s3.secretKey)
    )
    "createBuckets" (list (dict "name" $common.s3.bucket))
  )
-}}
{{- if $sw.values }}
{{- $yaml = mergeOverwrite $yaml $sw.values }}
{{- end }}
{{- toYaml $yaml -}}
{{- end }}
