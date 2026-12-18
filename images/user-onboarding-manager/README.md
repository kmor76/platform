# user-onboarding-manager

Контроллер GitOps-онбординга пользователей. Наблюдает за CRD
`PlatformUser` в namespace `<core>-users` и идемпотентно создаёт:

1. пользователя OpenLDAP `uid=<uid>,ou=users,<base>`;
2. членства в LDAP-группах `<tenant>-{admin,member,consumer}`;
3. IAM-пользователя SeaweedFS `<uid>`;
4. членства в IAM-группах `<tenant>-{admin,member,consumer}`;
5. access key SeaweedFS;
6. Secret `platform-user-<uid>` с LDAP- и S3-кредами.

## Что важно понимать

- **Один S3 access key на пользователя.** Если пользователь состоит в
  нескольких тенантах, ключ даёт объединение прав по всем его IAM-группам.
- **Пароль и ключ не ротируются при каждом reconcile.** Они переиспользуются
  из Secret. Ротация — удаление соответствующего поля из Secret.
- **`credentials.mode: external`** читает `LDAP_PASSWORD` из указанного
  Secret (SealedSecret/SOPS), но пишет результат в отдельный
  `platform-user-<uid>`: входной Secret не мутируется.
- **`credentials.password`** задаёт фиксированный LDAP-пароль прямо в CR.
  **Только для тестовых сценариев**: это plaintext в git, ArgoCD и etcd; в
  production используйте `mode: external`. Изменение поля обновляет пароль в
  LDAP; удаление оставляет текущий пароль из Secret. S3 access key всё равно
  создаётся/переиспользуется.
- **`credentials.s3ReuseLdapCredentials: true`** (только тестовые сценарии)
  задаёт S3-креды по LDAP: `AccessKeyId = uid` (4–128 alphanumeric),
  `SecretAccessKey` = LDAP-пароль (8–128 символов). Поддерживается и с
  `mode: generated`, и с `mode: external`. При смене пароля ключ
  пересоздаётся (через IAM `CreateAccessKey` с заданными
  `AccessKeyId`/`SecretAccessKey`).
- **`<tenant>-admin` получил S3-доступ** (тот же policy, что member). Это
  делает `tenant-onboarding-manager`; старые тенанты нужно пере reconcile-ить.
- **Технические заглушки в LDAP-группах.** Пустая `groupOfNames` невозможна,
  поэтому у группы без участников остаётся `cn=dummy,<base_dn>`. При
  добавлении пользователя контроллер удаляет `cn=dummy`, а также старый
  `cn=admin,<base_dn>` от предыдущих версий; при удалении последнего
  пользователя заглушка возвращается.
- **Keycloak ничего не делает.** LDAP-федерация read-only; новые пользователи
  и группы видны в токенах в течение `maxLifespan` (60 секунд).
- **Offboarding:** `deletionPolicy=Disable` снимает группы, блокирует
  LDAP-вход и деактивирует ключи; `Delete` удаляет LDAP/IAM-записи. Данные
  (бакеты, ноутбуки) не удаляются.

## Конфигурация

Все параметры приходят из env (см.
`deploy/core/templates/user-onboarding-manager.yaml`):

| Переменная | Назначение |
|---|---|
| `USERS_NAMESPACE` | namespace с `PlatformUser` (`<core>-users`) |
| `LDAP_URI`, `LDAP_BASE_DN`, `LDAP_BIND_DN`, `LDAP_USER_OU`, `LDAP_GROUP_OU`, `LDAP_ADMIN_PASSWORD` | OpenLDAP |
| `S3_ENDPOINT`, `S3_REGION`, `S3_ACCESS_KEY_ID`, `S3_SECRET_ACCESS_KEY`, `S3_ACCOUNT_ID` | SeaweedFS IAM |
| `SECRET_PREFIX` | префикс Secret (по умолчанию `platform-user-`) |
| `RESYNC_SECONDS` | таймаут watch и период полного resync |
| `DRY_RUN` | `true` — только логировать |
| `RUN_ONCE` | `true` — один проход и выход (для отладки/CronJob) |
| `LOG_LEVEL` | уровень логирования |

## Сборка и публикация

Образ собирается и публикуется workflow
[`.github/workflows/images.yaml`](../../.github/workflows/images.yaml) при
изменениях в `images/**` (теги: версия, `sha-<short>`, `latest`).
Вручную:

```bash
cd images/user-onboarding-manager
docker build -t ghcr.io/kmor76/user-onboarding-manager:0.4.0 .
docker login ghcr.io -u <github-логин>          # PAT со scope write:packages
docker push ghcr.io/kmor76/user-onboarding-manager:0.4.0
```

Тег указывается в `deploy/core/values.yaml` →
`common.userOnboardingManager.image.tag` (при смене версии обновите также
`version` в матрице workflow).

## Тесты

```bash
cd images/user-onboarding-manager
python3 -m venv .venv
. .venv/bin/activate
pip install -r requirements.txt pytest
pytest -q
```

## Ограничения

- IAM API SeaweedFS должен поддерживать `CreateUser`, `CreateAccessKey`,
  `ListAccessKey`, `AddUserToGroup`, `RemoveUserFromGroup`, а для режима
  `s3ReuseLdapCredentials` — заданные `AccessKeyId`/`SecretAccessKey` в
  `CreateAccessKey` (есть в SeaweedFS 4.53). Проверено на версии из
  `deploy/core/values/seaweedfs.yaml`.
- `uid` должен быть уникален в пределах платформы: LDAP DN и IAM user
  глобальны.
- Имена групп тенантов должны соответствовать
  `<tenant>-{admin,member,consumer}`; иначе контроллер их не увидит.
- `platform-admin` не управляется пользовательским онбордингом.
