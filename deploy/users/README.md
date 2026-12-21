# GitOps-онбординг пользователей

Источник истины для пользователей платформы — оверлей инстанса core:
`live/<cluster>/<core>/users/`. ArgoCD Application `<core>-users` синкает этот каталог
в namespace `<core>-users`; контроллер `user-onboarding-manager` превращает
`PlatformUser` в LDAP-учётку, членства в группах тенантов, S3 IAM-пользователя
и Secret с кредами.

Этот каталог (`deploy/users/`) не синкается: здесь только инструкция и
`examples/user.yaml`. Манифесты конкретного core лежат в `live/<cluster>/<core>/users/`
вместе с его `values.local.yaml`.

## Как добавить пользователя

1. Скопируйте пример в папку нужного core:

   ```bash
   cp deploy/users/examples/user.yaml live/cluster1/core/users/ivanov.yaml
   ```

2. Укажите `uid`, `displayName`, `email`, тенанты и роли:

   ```yaml
   apiVersion: platform.openlh.dev/v1alpha1
   kind: PlatformUser
   metadata:
     name: ivanov
   spec:
     uid: ivanov
     displayName: Ivan Ivanov
     email: ivanov@example.com
     memberships:
       - tenant: tenant1
         role: member
       - tenant: tenant2
         role: consumer
     credentials:
       mode: generated
     deletionPolicy: Disable
   ```

3. Добавьте файл в `live/<cluster>/<core>/users/kustomization.yaml`:

   ```yaml
   resources:
     - kmorkmor.yaml
     - ivanov.yaml
   ```

4. Откройте PR. После merge ArgoCD применит ресурс, контроллер выполнит
   reconcile.

## Роли

| Роль | LDAP-группа | S3 IAM-группа | Доступ |
|---|---|---|---|
| `admin` | `<tenant>-admin` | `<tenant>-admin` | RW в `<tenant>-private` и `<tenant>-public` |
| `member` | `<tenant>-member` | `<tenant>-member` | RW в `<tenant>-private` и `<tenant>-public` |
| `consumer` | `<tenant>-consumer` | `<tenant>-consumer` | RO в `<tenant>-public` |

Один S3 access key на пользователя. Если пользователь состоит в нескольких
тенантах, ключ даёт объединение прав по всем его группам.

## Креды

Контроллер создаёт Secret `platform-user-<uid>` в namespace `<core>-users`:

```text
LDAP_URL
LDAP_BIND_DN
LDAP_USERNAME
LDAP_PASSWORD
S3_ENDPOINT
S3_REGION
S3_ACCESS_KEY_ID
S3_SECRET_ACCESS_KEY
S3_TENANTS
S3_ROLES
```

По умолчанию секреты **не коммитятся в git**. `credentials.mode: generated`
означает, что пароль и ключ генерирует контроллер. При повторном reconcile
они не меняются.

Поле `spec.credentials.password` предназначено **только для тестовых
сценариев** (демо-стенд, тестовая учётка): его можно задать прямо в CR.

```yaml
spec:
  credentials:
    password: "known-secret"
```

Пароль из `spec.credentials.password` имеет приоритет над значением в Secret:
изменение поля обновляет пароль в LDAP. Если поле убрать, останется текущий
пароль из `platform-user-<uid>`. Это **plaintext в git, ArgoCD и etcd**,
видимый всем, у кого есть доступ к `PlatformUser`, поэтому в production так
делать нельзя. Используйте `mode: external`:

```yaml
spec:
  credentials:
    mode: external
    secretRef:
      name: ivanov-creds
```

В Secret должен быть ключ `LDAP_PASSWORD`. S3 access key всё равно создаёт
контроллер.

### Переиспользование LDAP-креда в S3 (тестовый режим)

Флаг `spec.credentials.s3ReuseLdapCredentials: true` задаёт S3-креды равными
LDAP-кредам: `S3_ACCESS_KEY_ID = spec.uid`, `S3_SECRET_ACCESS_KEY` = итоговый
LDAP-пароль (фиксированный, из `mode: external` или сгенерированный).

```yaml
spec:
  credentials:
    password: "test-password"
    s3ReuseLdapCredentials: true
```

Ограничения SeaweedFS: `uid` — 4–128 символов только `[A-Za-z0-9]`, пароль —
8–128 символов. При смене пароля контроллер пересоздаёт S3 access key.
Режим только для тестовых стендов: один секрет используется и в LDAP/Keycloak,
и в S3.

### Первичная выдача LDAP-пароля

Пароль нужен пользователю до первого входа в JupyterHub. Для MVP его забирает
администратор:

```bash
kubectl -n <core>-users get secret platform-user-ivanov \
  -o jsonpath='{.data.LDAP_PASSWORD}' | base64 -d
```

S3-креды можно инжектить в JupyterHub single-user pod, чтобы они были
доступны в ноутбуке. Для этого ServiceAccount JupyterHub в namespace тенанта
нужен `get` на Secret'ы в `<core>-users` (Role/RoleBinding создаются
отдельно). Пример `pre_spawn_hook` для JupyterHub:

```python
from kubernetes import client, config

async def inject_platform_credentials(spawner):
    config.load_incluster_config()
    core = client.CoreV1Api()
    name = f"platform-user-{spawner.user.name}"
    secret = core.read_namespaced_secret(name, "<core>-users")
    data = {
        key: value
        for key, value in (secret.data or {}).items()
        if key.startswith(("LDAP_", "S3_"))
    }
    import base64
    for key, value in data.items():
        spawner.environment[key] = base64.b64decode(value).decode()

c.KubeSpawner.pre_spawn_hook = inject_platform_credentials
```

## Проверка

```bash
kubectl -n <core>-users get platformusers
kubectl -n <core>-users get platformuser ivanov -o yaml
kubectl -n <core>-users get secret platform-user-ivanov
kubectl -n <core> logs deploy/<core>-user-onboarding-manager
```

В `status.conditions` должно быть `Ready=True`. В status также видны
`ldapDN`, `secretName`, `ldapMemberships`, `s3Groups`.

## Ротация

- **S3 key**: удалите ключи `S3_ACCESS_KEY_ID` / `S3_SECRET_ACCESS_KEY` из
  Secret или весь Secret. Следующий reconcile создаст новый ключ и
  деактивирует старый.
- **LDAP password**: при заданном `spec.credentials.password` измените поле
  в CR. Иначе удалите `LDAP_PASSWORD` из Secret — контроллер сгенерирует
  новый пароль. Удаление поля из CR само по себе пароль не ротирует:
  остаётся текущий из Secret.
- **Режим `s3ReuseLdapCredentials`**: изменение LDAP-пароля автоматически
  пересоздаёт S3 access key с тем же `AccessKeyId = uid` и новым secret.

Активные сессии Keycloak и JupyterHub могут жить до истечения TTL, даже если
пароль уже изменён.

## Offboarding

- Удалить членство из `spec.memberships` — контроллер снимет пользователя с
  групп тенанта; S3 key останется, но потеряет права на этот тенант.
- Удалить `PlatformUser` из git:
  - `deletionPolicy: Disable` (по умолчанию) — снять все группы,
    заблокировать LDAP-вход, деактивировать S3 keys, удалить Secret;
  - `deletionPolicy: Delete` — дополнительно удалить LDAP- и IAM-записи.

Бакеты, ноутбуки и данные не удаляются.

## Multi-core

В стенде с несколькими `core` (`core`, `core2`, ...) у каждого своя папка
пользователей — `live/cluster1/core/users/`, `live/cluster2/core2/users/`, ...
Application `<core>-users` по умолчанию синкает
`live/<cluster>/<common.name>/users` (путь собирается из `common.cluster` и
`common.name`; без `common.cluster` — `live/<common.name>/users`) в свой
namespace `<core>-users`. Поэтому пользователь попадает ровно в один core,
и `spec.platformCore` задавать не нужно.

Если же несколько core намеренно смотрят в один общий каталог (явный
`common.userOnboardingManager.users.path`, например `shared/users` с
kustomization.yaml), верните фильтр: задайте в values соответствующего core

```yaml
common:
  userOnboardingManager:
    platformCore: core
```

и в каждом `PlatformUser`:

```yaml
spec:
  platformCore: core
```

Если `platformCore` в values задан, а в `PlatformUser` — нет, контроллер
пропустит ресурс с предупреждением в логе.

## Миграция 0.16.0 → 0.17.0 (breaking): API-группа `platform.openlh.dev`

В 0.17.0 группа `PlatformUser` переименована:
`platform.gitflic.ru` → `platform.openlh.dev`. Kubernetes не умеет
переименовывать CRD, поэтому в кластере останутся оба CRD, а старые
`PlatformUser` станут «мёртвыми»: контроллер `0.2.0` смотрит только новую
группу.

Порядок перехода:

1. Собрать и опубликовать `user-onboarding-manager:0.2.0` (см.
   [`images/user-onboarding-manager/README.md`](../../images/user-onboarding-manager/README.md));
   тег уже указан в `deploy/core/values.yaml`.
2. Синкнуть core-umbrella — создастся CRD
   `platformusers.platform.openlh.dev`, ClusterRole с `apiGroups:
   platform.openlh.dev` и Deployment на новом образе.
3. Сохранить и удалить старый CRD (его объекты удалятся каскадно):

   ```bash
   kubectl get platformusers.platform.gitflic.ru -A -o yaml > platformusers-backup.yaml
   kubectl delete crd platformusers.platform.gitflic.ru
   ```

   > CRD помечен `Prune=false,Delete=false`, поэтому ArgoCD не удалит его сам.
   > Удаление CRD обходит финализатор контроллера: `deletionPolicy` не
   > выполняется — LDAP-учётки, IAM-ключи и Secret'ы `platform-user-*`
   > остаются на месте.

4. Синкнуть Application `<core>-users`: манифесты из `live/<cluster>/<core>/users/`
   пересоздадут пользователей в новой группе, контроллер `0.2.0` выполнит
   reconcile и обновит Secret'ы с лейблами `platform.openlh.dev/*`.

Данные LDAP/S3 при этом не теряются: в git хранятся только декларации
пользователей.

## Ограничения

- Один S3 key на пользователя: права объединяются по всем тенантам.
- Keycloak LDAP-федерация read-only; смена пароля через Keycloak не работает.
  Пароль меняется через Secret/ротацию.
- Контроллер требует, чтобы namespace тенанта имел
  `tenant.platform/tenant=true`, а onboarding был `ready`.
- `uid` должен быть уникальным в пределах платформы.
