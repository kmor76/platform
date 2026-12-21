# Singleuser-образ JupyterHub: PySpark + Iceberg

Кастомный `singleuser`-образ для JupyterHub из `deploy/tenant`. Собирается **на
базе** `quay.io/jupyterhub/k8s-singleuser-sample:4.3.5` — того же самого образа,
что уже прописан в tenant-чарте (важно для совпадения версий jupyterhub с hub,
иначе redirect-loop / 403, см. `deploy/tenant/README.md`).

Поверх базы добавляется полный стек для аналитики:

| Компонент | Что это | Версия |
|---|---|---|
| OpenJDK | JVM для Spark | 17 |
| `pyspark` (pip) | локальный `SparkSession` в ноутбуках | 3.5.1 |
| `pyiceberg` (pip) | Python-клиент Iceberg | 0.12.0 |
| `iceberg-spark-runtime-3.5_2.12` | интеграция Iceberg (REST-catalog) со Spark; внутри — `org.apache.iceberg.aws.s3.S3FileIO` | 1.12.0 |
| `software.amazon.awssdk:bundle` + `url-connection-client` | AWS SDK v2 — runtime для нативного S3-клиента Iceberg (`S3FileIO`) | 2.54.17 |
| `authmgr-oauth2-runtime` | [Dremio AuthManager for Apache Iceberg](https://github.com/dremio/iceberg-auth-manager) — OAuth2 AuthManager с обновлением токена через `refresh_token` grant | 1.3.0 |

Iceberg-runtime, AWSS SDK v2 и AuthManager кладутся в `jars/` установленного
pip-пакета `pyspark`, поэтому они попадают в classpath Spark автоматически — в
коде ноутбука не нужен `--packages`. Для работы с S3 (SeaweedFS warehouse) используется
**нативный клиент Iceberg `S3FileIO`** (схема `s3://`, свойства каталога `s3.*`),
а **не** Hadoop S3A — классы `hadoop-aws`/`aws-java-sdk` в образ не включены.

> **Регион AWS SDK — только `client.region`.** Свойства `s3.region` не существует
> (`S3FileIOProperties` его не знает), оно молча игнорируется. Тогда AWS SDK
> ищет регион через `DefaultAwsRegionProviderChain` (env `AWS_REGION`,
> `~/.aws/config`, EC2 IMDS) и на узлах без доступа к IMDS падает с
> `Unable to load region from any of the providers in the chain`. Поэтому всегда
> задавайте `spark.sql.catalog.iceberg.client.region`.

## Структура

```
images/singleuser-pyspark-iceberg/
├── Dockerfile                  # сам образ
├── requirements.txt            # пинованные pip-зависимости (для справки)
└── examples/
    ├── iceberg-rest.ipynb      # пример: локальный Spark (local[*]) + Iceberg REST + S3FileIO
    ├── iceberg-rest-jwt.ipynb  # то же, но REST-каталог за APISIX/OPA: JWT Keycloak (password grant)
    ├── iceberg-rest-jwt-authmgr.ipynb # JWT Keycloak + автообновление токена (Dremio AuthManager)
    ├── iceberg-tenant-rbac.ipynb # RBAC-тесты: tenant/namespace, platform-admin, consumer
    ├── iceberg-spark-tenant-rbac.ipynb # те же RBAC-сценарии через Spark SQL (два тенанта, две области)
    ├── iceberg-rest-k8s.ipynb  # то же, но Spark в master=k8s:// (экзекьюторы — поды)
    ├── starrocks-crud.ipynb    # StarRocks (MySQL-протокол): CREATE TABLE, INSERT, SELECT
    ├── spark-starrocks-iceberg.ipynb # Spark + StarRocks: общие Iceberg-таблицы через REST-каталог
    └── spark-k8s-executor-template.yaml  # pod template экзекьютора для k8s-режима
```

## Spark-on-Kubernetes (master=k8s://)

Помимо локального режима (`local[*]`) образ позволяет запускать Spark в
**`master=k8s://`**: драйвер работает внутри пода ноутбука, а экзекьюторы Spark
создаёт отдельными подами. Полный пример — `examples/iceberg-rest-k8s.ipynb`.

Требуется (настроено в `deploy/tenant`):

| Что | Зачем |
|---|---|
| `singleuser.serviceAccountName: <name>-spark` + `KubeSpawner.automount_service_account_token: true` | драйверу нужны права создавать поды экзекьюторов |
| `templates/spark-rbac.yaml` (SA `<name>-spark` + Role/RoleBinding `<name>-spark-driver`) | pods/services/configmaps/PVC и pods/log в namespace экземпляра (`common.name`) |
| `singleuser.extraEnv.K8S_NAMESPACE` / `SPARK_SA` / `IMAGE_PULL_SECRET` | ноутбук автоматически знает namespace, имя Spark SA и imagePullSecret своего экземпляра |
| NetworkPolicy | в tenant отключены, порты `7078/7079/4040` доступны без дополнительных правил |
| `examples/spark-k8s-executor-template.yaml` | обойти ENTRYPOINT образа и добавить `--add-opens` для JDK 17 |

Две особенности, из-за которых «в лоб» не работает:

* **ENTRYPOINT образа.** `docker-stacks`-образы имеют
  `ENTRYPOINT ["tini","--"]`, а Spark создаёт под экзекьютора с `args: ["executor"]`
  и не переопределяет `command` → `[FATAL tini] exec executor failed`. В pod
  template поэтому явно задан запуск `CoarseGrainedExecutorBackend`.
* **Java 17.** Spark 3.5 без `--add-opens` падает на
  `IllegalAccessError: ... does not export sun.nio.ch`; в том же шаблоне
  выставлен `JAVA_TOOL_OPTIONS`.

## Сборка и публикация

Образ собирается и публикуется workflow
[`.github/workflows/images.yaml`](../../.github/workflows/images.yaml)
(как и остальные образы платформы). Вручную:

```bash
cd images/singleuser-pyspark-iceberg
docker build -t ghcr.io/kmor76/singleuser-pyspark-iceberg:0.3.0 .
docker login ghcr.io -u <github-логин>       # PAT со scope write:packages
docker push ghcr.io/kmor76/singleuser-pyspark-iceberg:0.3.0
```

> Реестр и имя образа должны совпадать с `singleuser.image.name` в
> `deploy/tenant/values/jupyterhub.yaml`. Тег там же — заменить на реальный
> после публикации.

Проверить образ локально до пуша:

```bash
docker run --rm -it ghcr.io/kmor76/singleuser-pyspark-iceberg:0.3.0 \
  python3 -c "import pyspark, pyiceberg; print(pyspark.__version__, pyiceberg.__version__)"
```

### Доступ к реестру

Пакет `ghcr.io/kmor76/singleuser-pyspark-iceberg` **публичный**, поэтому кластер
тянет его без `imagePullSecret`. Для публикации нужен PAT GitHub со scope
`write:packages` (`docker login ghcr.io -u <логин>`) — либо используйте CI,
где достаточно `GITHUB_TOKEN`. Если образ зеркалируется в приватный реестр,
задайте `common.imagePullSecret` (см. `live/<cluster>/<name>/values.local.yaml`).

## Использование в ноутбуке

См. `examples/iceberg-rest.ipynb`. Кратко:

```python
from pyspark.sql import SparkSession

spark = (
    SparkSession.builder
    .master("local[*]")
    # Расширения Iceberg: MERGE/UPDATE/DELETE, процедуры, таблицы метаданных
    .config("spark.sql.extensions",
            "org.apache.iceberg.spark.extensions.IcebergSparkSessionExtensions")
    .config("spark.sql.catalog.iceberg",
            "org.apache.iceberg.spark.SparkCatalog")
    .config("spark.sql.catalog.iceberg.type", "rest")
    .config("spark.sql.catalog.iceberg.uri", ICEBERG_REST_URI)
    .config("spark.sql.catalog.iceberg.warehouse", "s3://<bucket>/warehouse")
    .config("spark.sql.catalog.iceberg.io-impl", "org.apache.iceberg.aws.s3.S3FileIO")
    .config("spark.sql.catalog.iceberg.s3.endpoint", S3_ENDPOINT)
    .config("spark.sql.catalog.iceberg.s3.access-key-id", S3_ACCESS_KEY)
    .config("spark.sql.catalog.iceberg.s3.secret-access-key", S3_SECRET_KEY)
    .config("spark.sql.catalog.iceberg.s3.path-style-access", "true")
    # Регион AWS SDK — это `client.region`; у S3FileIO НЕТ `s3.region`
    .config("spark.sql.catalog.iceberg.client.region", "us-east-1")
    .getOrCreate()
)

spark.sql("CREATE TABLE iceberg.db.events (id bigint, ts string) USING iceberg")
spark.sql("INSERT INTO iceberg.db.events VALUES (1, '2026-01-01')")
spark.sql("SELECT * FROM iceberg.db.events").show()
```

Endpoints/ключи — из конфигурации `deploy/core` (REST-метастор Iceberg и
SeaweedFS S3). В примере они задаются из переменных окружения с дефолтами-заглушками.

## JWT Keycloak (REST-каталог за APISIX/OPA)

Если JWT-проверка включена (`common.apisix.opa.auth.enabled: true` в
`deploy/core`), каталог доступен **только через APISIX** и каждый запрос к `/v1/*`
должен нести `Authorization: Bearer <jwt>` от клиента `iceberg`. Прямой
`iceberg-metastore:8181` токен не проверяет. Полный пример —
`examples/iceberg-rest-jwt.ipynb`; ключевое:

```python
# 1. Токен: password grant, публичный адрес Keycloak (из него собирается iss,
#    который сверяет OPA). client_id=iceberg, direct access grants включены.
TOKEN = requests.post(
    f"{KEYCLOAK_URL}/realms/{REALM}/protocol/openid-connect/token",
    data={"grant_type": "password", "client_id": "iceberg",
          "username": USERNAME, "password": PASSWORD,
          "scope": "openid email profile groups"},
).json()["access_token"]

# 2. Каталог — URI APISIX (без /v1: Iceberg добавит сам) + свойства токена
spark = (
    SparkSession.builder
    .config("spark.sql.catalog.iceberg", "org.apache.iceberg.spark.SparkCatalog")
    .config("spark.sql.catalog.iceberg.type", "rest")
    # Имена — из common.name/namespace экземпляра (см. «Параметризация» ниже)
    .config("spark.sql.catalog.iceberg.uri",
            "http://<name>-apisix-gateway.<namespace>.svc.cluster.local")
    .config("spark.sql.catalog.iceberg.rest.auth.type", "oauth2")
    .config("spark.sql.catalog.iceberg.token", TOKEN)
    # client_credentials-refresh у публичного клиента не работает
    .config("spark.sql.catalog.iceberg.token-refresh-enabled", "false")
    # ... warehouse/S3FileIO/s3.*/client.region — как в обычном примере
    .getOrCreate()
)
```

Что нужно помнить:

* **iss.** Keycloak с `KC_HOSTNAME_STRICT=false` собирает `iss` из `Host` запроса,
  а OPA ждёт `http://<name>-keycloak.<domain>:<httpPort>/realms/<realm>`.
  Токен, полученный по внутреннему `<name>-keycloak-http.<namespace>.svc.cluster.local`,
  даст другой `iss` и `401` — ходить за токеном нужно по публичному хосту.
* **Группы.** `*-member` — чтение и запись, `*-consumer` — только чтение
  (`files/opa/iceberg.rego`).
* **TTL.** Access-token живёт `expires_in` (обычно 300 с). Штатный
  `OAuth2Manager` Iceberg обновлять пользовательский JWT не умеет (его refresh —
  это `client_credentials`/token-exchange с `credential`, а клиент `iceberg`
  публичный), поэтому в `iceberg-rest-jwt.ipynb` стоит `token-refresh-enabled=false`
  и токен перевыпускается вручную. Если нужен автоматический refresh — см.
  `iceberg-rest-jwt-authmgr.ipynb` и раздел ниже.
* **S3 — мимо JWT.** APISIX/OPA защищают только REST API каталога; файлы идут в
  SeaweedFS через `S3FileIO` со своими ключами.

## JWT Keycloak + автообновление токена (Dremio AuthManager)

Если `SparkSession` должна жить дольше access-token (типичный случай: модель
обучается часами, а токен живёт 5 минут), используйте
`examples/iceberg-rest-jwt-authmgr.ipynb`. Вместо статического `token` там
подключается `com.dremio.iceberg.authmgr.oauth2.OAuth2Manager`:

```python
spark = (
    SparkSession.builder
    .config("spark.sql.catalog.iceberg", "org.apache.iceberg.spark.SparkCatalog")
    .config("spark.sql.catalog.iceberg.type", "rest")
    .config("spark.sql.catalog.iceberg.uri", ICEBERG_REST_URI)
    # --- Авторизация: Dremio AuthManager ---------------------------------
    .config("spark.sql.catalog.iceberg.rest.auth.type",
            "com.dremio.iceberg.authmgr.oauth2.OAuth2Manager")
    # issuer → discovery token endpoint; он же задаёт ожидаемый iss токена
    .config("spark.sql.catalog.iceberg.rest.auth.oauth2.issuer-url", KEYCLOAK_ISSUER)
    .config("spark.sql.catalog.iceberg.rest.auth.oauth2.grant-type", "password")
    .config("spark.sql.catalog.iceberg.rest.auth.oauth2.client-id", "iceberg")
    .config("spark.sql.catalog.iceberg.rest.auth.oauth2.client-auth", "none")
    .config("spark.sql.catalog.iceberg.rest.auth.oauth2.resource-owner.username", USERNAME)
    .config("spark.sql.catalog.iceberg.rest.auth.oauth2.resource-owner.password", PASSWORD)
    # без scope groups в токене не будет claim groups → OPA вернёт 401
    .config("spark.sql.catalog.iceberg.rest.auth.oauth2.scope", "openid email profile groups")
    .config("spark.sql.catalog.iceberg.rest.auth.oauth2.token-refresh.enabled", "true")
    # ... warehouse/S3FileIO/s3.*/client.region — как в обычном примере
    .getOrCreate()
)
```

Почему именно Dremio AuthManager:

* первый токен — **password grant** (публичный клиент `iceberg`, `client-auth=none`);
* дальше — **refresh_token grant** за `safety-window` (10 с) до истечения;
* если refresh-токен истёк/отозван — **сам откатывается на password grant**;
* транзиентные ошибки refresh ретраятся с backoff и учётом `Retry-After`;
* claim `groups`/`aud`/`azp`/`iss` после refresh сохраняются, так что OPA
  продолжает пропускать запросы.

### Параметризация под инстанс

Ноутбук не хардкодит имена: всё выводится из `common.name` / `common.domain`
(`deploy/core/values.yaml`), дефолты соответствуют развёрнутому `core`.
Для второго экземпляра достаточно задать env в поде ноутбука:

| Переменная | Default | Что задаёт |
|---|---|---|
| `CORE_NAME` | `core` | префикс имён (`<name>-apisix-gateway`, `<name>-keycloak`, ...) |
| `CORE_NAMESPACE` | = `CORE_NAME` | namespace экземпляра |
| `CORE_DOMAIN` | `89.169.130.142.nip.io` | домен публичных хостов |
| `GATEWAY_HTTP_PORT` | `30080` | NodePort ingress-nginx |
| `ICEBERG_REST_URI` | `<name>-apisix-gateway.<ns>.svc` | адрес каталога (APISIX) |
| `KEYCLOAK_URL` | `<name>-keycloak.<domain>:<порт>` | issuer/токен (только публичный хост) |
| `KEYCLOAK_USERNAME` / `KEYCLOAK_PASSWORD` | — (обязательно задать) | пользователь realm из `PlatformUser` (встроенных tenant-учёток нет) |
| `AUTHMGR_WAIT_SECONDS` | `expires_in + 20` | сколько ждать в проверке refresh |

Preflight-ячейка сама печатает `issuer`, claim'ы токена и **режим OPA**: если
`common.apisix.opa.auth.enabled=false` (как на текущем `core`), она честно
предупреждает, что каталог пускает без токена и успешный запрос не доказывает
работу JWT. Там же проверяется публичный ingress APISIX
(`common.apisix.ingress.enabled`): при `404` из пода ноутбука каталог всё равно
доступен, а снаружи — нет.

Полезные свойства (значения по умолчанию):

| Свойство (`...rest.auth.oauth2.`) | Default | Что делает |
|---|---|---|
| `token-refresh.safety-window` | `PT10S` | за сколько до `exp` обновлять токен |
| `token-refresh.idle-timeout` | `PT30S` | сколько держать токен свежим после последней активности |
| `token-refresh.max-retries` | `3` | ретраи транзиентных ошибок refresh |

> **Секреты.** `resource-owner.username/password` попадают в конфиг Spark-сессии
> (видно в Spark UI). Для прода — `smallrye.config.locations=/path/to/oauth2.properties`
> (файл 0600) или env `REST_AUTH_OAUTH2_RESOURCE_OWNER_USERNAME/PASSWORD`.
