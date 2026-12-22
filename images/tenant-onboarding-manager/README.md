# tenant-onboarding-manager

CronJob-контроллер онбординга тенантов для lakehouse. Запускается в namespace
`core` (или в namespace конкретного экземпляра core), находит Kubernetes
namespace с лейблом `tenant.platform/tenant=true` и идемпотентно создаёт:

1. LDAP-группы `<tenant>-admin`, `<tenant>-member`, `<tenant>-consumer`;
2. S3-бакеты `<tenant>-private`, `<tenant>-public`;
3. IAM-группы `<tenant>-admin`, `<tenant>-member`, `<tenant>-consumer` и
   managed policy из шаблонов `deploy/core/files/s3-policies/`;
   технического IAM-пользователя `<tenant>-starrocks` с access key и Secret
   `<tenant>-starrocks-s3` для StarRocks shared-data (если тенант запросил);
4. Iceberg namespaces `<tenant>-private` и `<tenant>-public` с `location`
   на соответствующие S3-бакеты;
5. OIDC-клиент тенанта в Keycloak (если тенант его запросил);
6. SQL для StarRocks LDAP-синхронизации: по LDAP-группам
   `<tenant>-admin/-member/-consumer` и политике
   `<tenant>-starrocks-ldap-policy` обновляет ConfigMap
   `<tenant>-starrocks-ldap-sync` (`sync.sql` + `state.json`). SQL создаёт
   LDAP-пользователей StarRocks, выдаёт/отзывает гранты и удаляет ушедших из
   групп пользователей; применяется PostSync hook'ом и CronJob'ом в tenant'е.
7. Сервисные confidential-клиенты Keycloak для доступа StarRocks к Iceberg REST
   каталогу (если тенант их запросил): `<tenant>-starrocks` (member-каталог) и
   `<tenant>-starrocks-consumer` (read-only каталог `lakehouse_public`):
   client credentials, `aud=iceberg`, hardcoded claim `groups`.

### Технический S3-пользователь StarRocks shared-data

Контракт с tenant-чартом (аннотации Namespace):

- `tenant.platform/starrocks-s3-enabled` — `"true"`/`"false"`;
- `tenant.platform/starrocks-s3-secret-name` — имя Secret в namespace тенанта;
- `tenant.platform/starrocks-s3-endpoint`, `-region`, `-bucket`, `-path` —
  параметры S3.

Менеджер создаёт/обновляет IAM-пользователя `<tenant>-starrocks`, добавляет
его в IAM-группу `<tenant>-member`, обеспечивает один активный access key и
пишет Secret с ключами `endpoint`, `region`, `bucket`, `path`, `access-key`,
`secret-key`. Шаг сверяется и у уже `ready` тенантов; статус —
`tenant.platform/onboarding-starrocks-s3: ready|failed|disabled`.

### StarRocks LDAP-синхронизация

Контракт с tenant-чартом:

- Namespace-аннотации:
  - `tenant.platform/starrocks-ldap-enabled` — `"true"`/`"false"`;
  - `tenant.platform/starrocks-ldap-policy-name` — ConfigMap с `policy.json`;
  - `tenant.platform/starrocks-ldap-sync-name` — ConfigMap с результатом.
- ConfigMap политики в namespace тенанта с ключом `policy.json`:
  `{"roleGrants": {"admin": [...], "member": [...], "consumer": [...]}, "userDnPattern": "uid=${USER},ou=users,..."}`.
  `userDnPattern` подставляется в `CREATE/ALTER USER ... AS '<dn>'`.
- ConfigMap синхронизации обновляется менеджером: `sync.sql` (готовый для
  построчного применения через `mysql`) и `state.json` (накопительная история
  управляемых пользователей и когда-либо выданных им грантов). SQL
  декларативный и самодостаточный: повторное применение гарантирует LDAP-auth
  и гранты, отзывает снятые гранты и удаляет ушедших из групп пользователей.

Шаг сверяется при каждом запуске, даже если тенант уже `ready`; статус —
`tenant.platform/onboarding-starrocks-ldap: ready|failed|disabled`.

### Сервисный клиент StarRocks -> Iceberg REST

Контракт с tenant-чартом:

- Namespace-аннотации:
  - `tenant.platform/starrocks-iceberg-enabled` — `"true"`/`"false"`;
  - `tenant.platform/starrocks-iceberg-client-id` — clientId в Keycloak
    (по умолчанию `<tenant>-starrocks`);
  - `tenant.platform/starrocks-iceberg-secret-name` — Secret с
    `client-secret`;
  - `tenant.platform/starrocks-iceberg-groups` — группы через запятую
    (попадают в claim `groups` как JSON-массив);
  - `tenant.platform/starrocks-iceberg-readonly-enabled` — `"true"`/`"false"`;
  - `tenant.platform/starrocks-iceberg-readonly-client-id` — clientId
    read-only клиента (по умолчанию `<tenant>-starrocks-consumer`);
  - `tenant.platform/starrocks-iceberg-readonly-secret-name` — Secret с
    `client-secret` (по умолчанию `<tenant>-starrocks-iceberg-ro`);
  - `tenant.platform/starrocks-iceberg-readonly-groups` — группы read-only
    клиента (по умолчанию должны быть `<tenant>-consumer`).
- Secret в namespace тенанта с ключом `client-secret`.

Менеджер идемпотентно создаёт/обновляет один или оба confidential-клиента с
`serviceAccountsEnabled=true`, audience mapper (`aud=iceberg`) и hardcoded
claim `groups`. Шаг сверяется при каждом запуске, даже если тенант уже
`ready`; статус — `tenant.platform/onboarding-starrocks-iceberg:
ready|failed|disabled`.

### OIDC-клиент тенанта

Контракт с tenant-чартом:

- Namespace-аннотации:
  - `tenant.platform/oidc-enabled` — `"true"`/`"false"`;
  - `tenant.platform/oidc-client-id` — clientId в Keycloak;
  - `tenant.platform/oidc-redirect-uris` — redirect URI через запятую/пробел;
  - `tenant.platform/oidc-secret-name` — имя Secret с `client-secret`;
  - `tenant.platform/oidc-web-origins` — опционально.
- Secret в namespace тенанта с ключом `client-secret`.

Менеджер идемпотентно создаёт/обновляет confidential-клиента: standard flow,
scopes `groups`, redirect URIs, web origins. Статус шага —
`tenant.platform/onboarding-oidc: ready|failed|disabled`.

OIDC-клиент сверяется даже у уже готового tenant'а (`onboarding-status: ready`),
чтобы исправлять ручные удаления/изменения в Keycloak. Остальные шаги при этом
по-прежнему пропускаются по `spec-hash`.

## Что важно понимать

- **LDAP-группы создаются с технической заглушкой.** `groupOfNames` требует
  минимум один `member`, поэтому новая группа получает
  `cn=dummy,<base_dn>`. `user-onboarding-manager` удаляет заглушку, когда в
  группе появляется реальный пользователь.
- **IAM-группы не связаны с LDAP автоматически.** SeaweedFS IAM groups — это
  группы IAM-пользователей. Пользователей и их членство создаёт
  `user-onboarding-manager` (см. `images/user-onboarding-manager/`).
  `tenant-onboarding-manager` дополнительно создаёт только технического
  IAM-пользователя `<tenant>-starrocks` для shared-data StarRocks.
- **Bucket policy не создаются.** Policy привязана к IAM-группе, а бакеты
  перечислены в `Resource`.
- **У `<tenant>-admin` теперь есть S3-доступ**: IAM-группа и policy
  `tenant-admin.json` дают RW в `<tenant>-private`/`<tenant>-public`. Для
  старых тенантов нужен повторный reconcile (снять аннотации онбординга или
  включить `forceReconcile`).
- **Iceberg `location` пока не используется текущим `JdbcCatalog`.** Namespace
  создаётся с location, но таблицы без явного `LOCATION` уходят в
  `s3://lakehouse/warehouse/...`. Для переноса таблиц в бакеты тенанта нужен
  `TenantJdbcCatalog` или explicit `LOCATION`.
- **Offboarding не реализован.** Снятие лейбла/удаление namespace не удаляет
  созданные ресурсы.

## Конфигурация

Все параметры приходят из env (см. `deploy/core/templates/tenant-onboarding-manager.yaml`):

| Переменная | Назначение |
|---|---|
| `LABEL_SELECTOR` | селектор namespace с тенантами (`tenant.platform/tenant=true`) |
| `ADDITIONAL_LABEL_SELECTOR` | дополнительный селектор, например `tenant.platform/core=core` |
| `LDAP_URI`, `LDAP_BASE_DN`, `LDAP_BIND_DN`, `LDAP_GROUP_OU`, `LDAP_ADMIN_PASSWORD` | OpenLDAP |
| `S3_ENDPOINT`, `S3_REGION`, `S3_ACCESS_KEY_ID`, `S3_SECRET_ACCESS_KEY`, `S3_ACCOUNT_ID` | SeaweedFS S3/IAM |
| `ICEBERG_REST_URI` | Iceberg REST metastore (внутренний Service) |
| `ICEBERG_OAUTH_AUDIENCE` | audience для сервисных клиентов StarRocks (`iceberg`) |
| `KEYCLOAK_URL` | Keycloak Admin API (внутренний Service; пусто — OIDC-шаг падает только если тенант его запросил) |
| `KEYCLOAK_REALM` | realm для клиентов тенантов (`platform`) |
| `KEYCLOAK_ADMIN_USER` / `KEYCLOAK_ADMIN_PASSWORD` | fallback: bootstrap-администратор master |
| `KEYCLOAK_CLIENT_ID` / `KEYCLOAK_CLIENT_SECRET` | предпочтительно: service account с `manage-clients` (client credentials) |
| `POLICY_TEMPLATE_DIR` | каталог с шаблонами policy (ConfigMap) |
| `DRY_RUN` | `true` — только логировать действия |
| `FORCE_RECONCILE` | `true` — обрабатывать и уже готовые tenant'ы |
| `LOG_LEVEL` | уровень логирования |

## Сборка и публикация

Образ собирается и публикуется workflow
[`.github/workflows/images.yaml`](../../.github/workflows/images.yaml) при
изменениях в `images/**` (теги: версия, `sha-<short>`, `latest`).
Вручную:

```bash
cd images/tenant-onboarding-manager
docker build -t ghcr.io/kmor76/tenant-onboarding-manager:0.4.3 .
docker login ghcr.io -u <github-логин>          # PAT со scope write:packages
docker push ghcr.io/kmor76/tenant-onboarding-manager:0.4.3
```

Тег указывается в `deploy/core/values.yaml` →
`common.tenantOnboardingManager.image.tag` (при смене версии обновите также
`version` в матрице workflow).

## Тесты

```bash
cd images/tenant-onboarding-manager
python3 -m venv .venv
. .venv/bin/activate
pip install -r requirements.txt pytest
pytest -q
```
