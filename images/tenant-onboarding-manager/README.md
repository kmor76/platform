# tenant-onboarding-manager

CronJob-контроллер онбординга тенантов для lakehouse. Запускается в namespace
`core` (или в namespace конкретного экземпляра core), находит Kubernetes
namespace с лейблом `tenant.platform/tenant=true` и идемпотентно создаёт:

1. LDAP-группы `<tenant>-admin`, `<tenant>-member`, `<tenant>-consumer`;
2. S3-бакеты `<tenant>-private`, `<tenant>-public`;
3. IAM-группы `<tenant>-admin`, `<tenant>-member`, `<tenant>-consumer` и
   managed policy из шаблонов `deploy/core/files/s3-policies/`;
4. Iceberg namespaces `<tenant>-private` и `<tenant>-public` с `location`
   на соответствующие S3-бакеты.

## Что важно понимать

- **LDAP-группы создаются с технической заглушкой.** `groupOfNames` требует
  минимум один `member`, поэтому новая группа получает
  `cn=dummy,<base_dn>`. `user-onboarding-manager` удаляет заглушку, когда в
  группе появляется реальный пользователь.
- **IAM-группы не связаны с LDAP автоматически.** SeaweedFS IAM groups — это
  группы IAM-пользователей. Менеджер не создаёт IAM users/access keys.
  Пользователей и их членство создаёт `user-onboarding-manager` (см.
  `images/user-onboarding-manager/`).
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
docker build -t ghcr.io/kmor76/tenant-onboarding-manager:0.1.3 .
docker login ghcr.io -u <github-логин>          # PAT со scope write:packages
docker push ghcr.io/kmor76/tenant-onboarding-manager:0.1.3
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
