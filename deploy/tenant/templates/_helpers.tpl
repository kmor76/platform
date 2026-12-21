{{/*
Имя экземпляра tenant: namespace дочернего приложения, имя AppProject,
префикс Application/release'ов, имён ресурсов дочернего чарта и публичного
хоста.

Одно значение делает экземпляр самодостаточным: второй tenant-umbrella с
common.name=tenant2 не пересекается с первым ни именами объектов, ни хостами.

Валидация: DNS-label (это имя namespace) и максимум 24 символа. Ограничение
длины — чтобы "<name>-<chart>" и ClusterIP-DNS оставались валидными для самого
длинного суффикса (jupyterhub-user-scheduler) и чтобы имена не расползались.
*/}}
{{- define "tenant.name" -}}
{{- $name := required "common.name is required (e.g. tenant)" .Values.common.name -}}
{{- if not (regexMatch "^[a-z]([-a-z0-9]{0,22}[a-z0-9])?$" $name) -}}
{{- fail (printf "common.name %q must be a lowercase DNS label of at most 24 characters ([a-z0-9-], start with a letter)" $name) -}}
{{- end -}}
{{- $name -}}
{{- end }}

{{/*
Имя объекта с префиксом экземпляра: "<name>-<suffix>".
Аргументы: list <ctx> <suffix>.
Пример: (list . "jupyterhub") -> "tenant2-jupyterhub".
*/}}
{{- define "tenant.prefixed" -}}
{{- $ctx := index . 0 -}}
{{- $suffix := index . 1 -}}
{{- printf "%s-%s" (include "tenant.name" $ctx) $suffix | trunc 53 | trimSuffix "-" -}}
{{- end }}

{{/*
Публичный хост сервиса экземпляра.

Порядок: явный override (<service>Host в common.hosts) ->
"<name>-<service>.<common.domain>" -> пустая строка (публикация выключена).
Аргументы: list <ctx> <service>.
Пример: (list . "jupyter") -> "tenant2-jupyter.89.169.130.142.nip.io".
*/}}
{{- define "tenant.host" -}}
{{- $ctx := index . 0 -}}
{{- $service := index . 1 -}}
{{- $hosts := $ctx.Values.common.hosts | default dict -}}
{{- $override := index $hosts (printf "%sHost" $service) -}}
{{- $domain := $ctx.Values.common.domain | default "" -}}
{{- if $override -}}
{{- $override -}}
{{- else if $domain -}}
{{- printf "%s-%s.%s" (include "tenant.name" $ctx) $service $domain -}}
{{- end -}}
{{- end }}

{{/* Публичный хост JupyterHub. */}}
{{- define "tenant.jupyterHost" -}}{{ include "tenant.host" (list . "jupyter") }}{{- end }}

{{/*
Публичный хост демо-сервиса за OIDC-gateway тенанта:
"<name>-demo.<domain>" (override — common.hosts.demoHost).
*/}}
{{- define "tenant.demoHost" -}}{{ include "tenant.host" (list . "demo") }}{{- end }}

{{/*
Публичный хост CloudBeaver: поддомен demo-хоста, чтобы браузер отправлял
общую cookie oauth2-proxy (cookie-domain .<demoHost>) и на demo, и на
CloudBeaver. Override — common.hosts.cloudbeaverHost.
*/}}
{{- define "tenant.cloudbeaverHost" -}}
{{- $hosts := .Values.common.hosts | default dict -}}
{{- $override := index $hosts "cloudbeaverHost" -}}
{{- if $override -}}
{{- $override -}}
{{- else if (include "tenant.demoHost" .) -}}
{{- printf "cloudbeaver.%s" (include "tenant.demoHost" .) -}}
{{- end -}}
{{- end }}

{{/*
clientId OIDC-клиента тенанта в Keycloak (core). Один клиент используется и
oauth2-proxy, и JupyterHub; по умолчанию совпадает с common.name.
*/}}
{{- define "tenant.oidcClientId" -}}
{{- .Values.common.oidc.clientId | default (include "tenant.name" .) -}}
{{- end }}

{{/*
Issuer Keycloak (core) для OIDC-клиента тенанта.

Порядок:
  1. common.oidc.issuerUrl — явный адрес (например, https://sso.example.com/realms/platform);
  2. "http://<platformCore>-keycloak.<common.domain>:<ingress.httpPort>/realms/<oidc.realm>"
     — когда заданы common.platformCore и common.domain;
  3. пустая строка — вызывающий шаблон обязан проверить и упасть с понятной
     ошибкой (см. templates/oauth2-proxy-app.yaml и values/jupyterhub.yaml).

Адрес обязан совпадать с issuer, который публикует Keycloak (host:port
публичного ingress), иначе oauth2-proxy/JupyterHub не пройдут discovery.
*/}}
{{- define "tenant.oidcIssuer" -}}
{{- $issuer := .Values.common.oidc.issuerUrl | default "" -}}
{{- if not $issuer -}}
{{- $core := .Values.common.platformCore | default "" -}}
{{- $domain := .Values.common.domain | default "" -}}
{{- if and $core $domain -}}
{{- $issuer = printf "http://%s-keycloak.%s:%v/realms/%s" $core $domain .Values.common.ingress.httpPort .Values.common.oidc.realm -}}
{{- end -}}
{{- end -}}
{{- $issuer -}}
{{- end }}

{{/*
Внутренний ClusterIP-DNS экземпляра:
  "<name>-<service>.<name>.svc.cluster.local".
Аргументы: list <ctx> <service>. Пример: (list . "jupyterhub-proxy-public").
*/}}
{{- define "tenant.svc" -}}
{{- $ctx := index . 0 -}}
{{- $service := index . 1 -}}
{{- printf "%s.%s.svc.cluster.local" (include "tenant.prefixed" (list $ctx $service)) (include "tenant.name" $ctx) -}}
{{- end }}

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
(mergeOverwrite): секреты и точечные правки из live/<cluster>/<name>/values.local.yaml.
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

{{/*
Общие helm.values для приложения oauth2-proxy (OIDC-gateway тенанта,
forward-auth для ingress-nginx).
Источник — values/oauth2-proxy.yaml, оверлей — gateway.values.
*/}}
{{- define "argocd.oauth2-proxy.values" -}}
{{- include "argocd.childValues" (dict "file" "values/oauth2-proxy.yaml" "app" "gateway" "ctx" .) -}}
{{- end }}

{{/*
Режим StarRocks-кластера тенанта: shared-nothing (FE+BE) или shared-data
(FE+CN + общий S3). Валидируется, чтобы опечатка не привела к пустому
кластеру без BE/CN.
*/}}
{{- define "tenant.starrocksMode" -}}
{{- $mode := .Values.common.starrocks.mode | default "shared-nothing" -}}
{{- if not (or (eq $mode "shared-nothing") (eq $mode "shared-data")) -}}
{{- fail (printf "common.starrocks.mode %q must be shared-nothing or shared-data" $mode) -}}
{{- end -}}
{{- $mode -}}
{{- end }}

{{/*
S3-эндпоинт для shared-data хранилища StarRocks (SeaweedFS core).
Порядок: common.starrocks.sharedData.s3.endpoint -> внутренний Service
"<platformCore>-seaweedfs-s3.<platformCore>.svc.cluster.local:8333".
*/}}
{{- define "tenant.starrocksS3Endpoint" -}}
{{- $endpoint := .Values.common.starrocks.sharedData.s3.endpoint | default "" -}}
{{- if not $endpoint -}}
{{- $core := .Values.common.platformCore | default "" -}}
{{- if $core -}}
{{- $endpoint = printf "http://%s-seaweedfs-s3.%s.svc.cluster.local:8333" $core $core -}}
{{- end -}}
{{- end -}}
{{- $endpoint -}}
{{- end }}

{{/*
Хост OpenLDAP core для StarRocks LDAP-аутентификации.
Порядок: common.starrocks.ldap.serverHost -> внутренний Service
"<platformCore>-openldap.<platformCore>.svc.cluster.local".
*/}}
{{- define "tenant.starrocksLdapServerHost" -}}
{{- $host := .Values.common.starrocks.ldap.serverHost | default "" -}}
{{- if not $host -}}
{{- $core := .Values.common.platformCore | default "" -}}
{{- if $core -}}
{{- $host = printf "%s-openldap.%s.svc.cluster.local" $core $core -}}
{{- end -}}
{{- end -}}
{{- if not $host -}}
{{- fail "common.starrocks.ldap.serverHost (or common.platformCore) is required when common.starrocks.ldap.enabled=true" -}}
{{- end -}}
{{- $host -}}
{{- end }}

{{/*
DN-паттерн пользователя LDAP для явного DN в CREATE/ALTER USER StarRocks:
uid=${USER},ou=users,<baseDn>. Не попадает в fe.conf, потому что StarRocks
раскрывает ${...} в конфиге как переменные окружения.
*/}}
{{- define "tenant.starrocksLdapBindDnPattern" -}}
{{- $pattern := .Values.common.starrocks.ldap.bindDnPattern | default "" -}}
{{- if not $pattern -}}
{{- $base := .Values.common.starrocks.ldap.baseDn | default "" -}}
{{- if not $base -}}
{{- fail "common.starrocks.ldap.baseDn (or common.starrocks.ldap.bindDnPattern) is required when common.starrocks.ldap.enabled=true" -}}
{{- end -}}
{{- $pattern = printf "uid=${USER},ou=users,%s" $base -}}
{{- end -}}
{{- $pattern -}}
{{- end }}

{{/*
Общие helm.values для приложения cloudbeaver (веб-SQL-клиент тенанта).
Источник — values/cloudbeaver.yaml, оверлей — cloudbeaver.values.
*/}}
{{- define "argocd.cloudbeaver.values" -}}
{{- include "argocd.childValues" (dict "file" "values/cloudbeaver.yaml" "app" "cloudbeaver" "ctx" .) -}}
{{- end }}

{{/*
Общие helm.values для приложения starrocks (кластер StarRocks тенанта).
Источник — values/starrocks.yaml, оверлей — starrocks.values.
*/}}
{{- define "argocd.starrocks.values" -}}
{{- include "argocd.childValues" (dict "file" "values/starrocks.yaml" "app" "starrocks" "ctx" .) -}}
{{- end }}

{{/*
Включён ли StarRocks Iceberg REST catalog: оба флага starrocks.enabled и
starrocks.iceberg.enabled. Возвращает "true" или пустую строку.
*/}}
{{- define "tenant.starrocksIcebergEnabled" -}}
{{- $sr := .Values.common.starrocks | default dict -}}
{{- $iceberg := $sr.iceberg | default dict -}}
{{- if and $sr.enabled $iceberg.enabled -}}true{{- end -}}
{{- end }}

{{/*
Включён ли read-only Iceberg-каталог StarRocks (public namespace).
*/}}
{{- define "tenant.starrocksIcebergReadOnlyEnabled" -}}
{{- $iceberg := ((.Values.common.starrocks | default dict).iceberg | default dict) -}}
{{- $ro := $iceberg.readOnly | default dict -}}
{{- if and (eq (include "tenant.starrocksIcebergEnabled" .) "true") $ro.enabled -}}true{{- end -}}
{{- end }}

{{/*
Имя основного Iceberg-каталога StarRocks (member).
*/}}
{{- define "tenant.starrocksIcebergCatalogName" -}}
{{- $iceberg := ((.Values.common.starrocks | default dict).iceberg | default dict) -}}
{{- $iceberg.catalogName | default "lakehouse" -}}
{{- end }}

{{/*
Имя read-only Iceberg-каталога StarRocks (consumer).
*/}}
{{- define "tenant.starrocksIcebergReadOnlyCatalogName" -}}
{{- $iceberg := ((.Values.common.starrocks | default dict).iceberg | default dict) -}}
{{- $ro := $iceberg.readOnly | default dict -}}
{{- $ro.catalogName | default "lakehouse_public" -}}
{{- end }}

{{/*
clientId сервисного клиента Keycloak для StarRocks Iceberg.
Пусто -> <tenant>-starrocks.
*/}}
{{- define "tenant.starrocksIcebergClientId" -}}
{{- $iceberg := ((.Values.common.starrocks | default dict).iceberg | default dict) -}}
{{- $iceberg.clientId | default (printf "%s-starrocks" (include "tenant.name" .)) -}}
{{- end }}

{{/*
clientId read-only сервисного клиента StarRocks Iceberg.
Пусто -> <tenant>-starrocks-consumer.
*/}}
{{- define "tenant.starrocksIcebergReadOnlyClientId" -}}
{{- $ro := (((.Values.common.starrocks | default dict).iceberg | default dict).readOnly | default dict) -}}
{{- $ro.clientId | default (printf "%s-starrocks-consumer" (include "tenant.name" .)) -}}
{{- end }}

{{/*
Группы claim groups сервисного клиента StarRocks (через запятую).
Пусто -> [<tenant>-member].
*/}}
{{- define "tenant.starrocksIcebergGroups" -}}
{{- $iceberg := ((.Values.common.starrocks | default dict).iceberg | default dict) -}}
{{- $groups := $iceberg.groups | default list -}}
{{- if not $groups -}}
{{- $groups = list (printf "%s-member" (include "tenant.name" .)) -}}
{{- end -}}
{{- join "," $groups -}}
{{- end }}

{{/*
Группы claim groups read-only сервисного клиента StarRocks (через запятую).
Пусто -> [<tenant>-consumer].
*/}}
{{- define "tenant.starrocksIcebergReadOnlyGroups" -}}
{{- $ro := (((.Values.common.starrocks | default dict).iceberg | default dict).readOnly | default dict) -}}
{{- $groups := $ro.groups | default list -}}
{{- if not $groups -}}
{{- $groups = list (printf "%s-consumer" (include "tenant.name" .)) -}}
{{- end -}}
{{- join "," $groups -}}
{{- end }}

{{/*
Используют ли Iceberg-каталоги StarRocks технический S3-ключ shared-data
(Secret <tenant>-starrocks-s3, создаётся tenant-onboarding-manager).
*/}}
{{- define "tenant.starrocksIcebergUsesTechnicalS3" -}}
{{- $iceberg := ((.Values.common.starrocks | default dict).iceberg | default dict) -}}
{{- $s3 := $iceberg.s3 | default dict -}}
{{- if and (eq (include "tenant.starrocksMode" .) "shared-data") (not $s3.accessKey) (not $s3.secretKey) -}}true{{- end -}}
{{- end }}

{{/*
REST endpoint Iceberg-каталога core (APISIX gateway).
Пусто -> http://<platformCore>-apisix-gateway.<platformCore>.svc.cluster.local.
*/}}
{{- define "tenant.starrocksIcebergRestUri" -}}
{{- $iceberg := ((.Values.common.starrocks | default dict).iceberg | default dict) -}}
{{- $uri := $iceberg.restUri | default "" -}}
{{- if not $uri -}}
{{- $core := .Values.common.platformCore | default "" -}}
{{- if $core -}}
{{- $uri = printf "http://%s-apisix-gateway.%s.svc.cluster.local" $core $core -}}
{{- end -}}
{{- end -}}
{{- $uri -}}
{{- end }}

{{/*
Token endpoint Keycloak для OAuth2 client_credentials StarRocks.
Собирается из публичного issuer (tenant.oidcIssuer), чтобы iss в токене
совпадал с ожидаемым в OPA.
*/}}
{{- define "tenant.starrocksIcebergTokenUri" -}}
{{- $issuer := include "tenant.oidcIssuer" . -}}
{{- if $issuer -}}
{{- printf "%s/protocol/openid-connect/token" $issuer -}}
{{- end -}}
{{- end }}
