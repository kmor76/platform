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

Iceberg-runtime и AWSS SDK v2 кладутся в `jars/` установленного pip-пакета
`pyspark`, поэтому они попадают в classpath Spark автоматически — в коде ноутбука
не нужен `--packages`. Для работы с S3 (SeaweedFS warehouse) используется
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
    ├── iceberg-rest-k8s.ipynb  # то же, но Spark в master=k8s:// (экзекьюторы — поды)
    └── spark-k8s-executor-template.yaml  # pod template экзекьютора для k8s-режима
```

## Spark-on-Kubernetes (master=k8s://)

Помимо локального режима (`local[*]`) образ позволяет запускать Spark в
**`master=k8s://`**: драйвер работает внутри пода ноутбука, а экзекьюторы Spark
создаёт отдельными подами. Полный пример — `examples/iceberg-rest-k8s.ipynb`.

Требуется (настроено в `deploy/tenant`):

| Что | Зачем |
|---|---|
| `singleuser.serviceAccountName: spark` + `KubeSpawner.automount_service_account_token: true` | драйверу нужны права создавать поды экзекьюторов |
| `templates/spark-rbac.yaml` (SA `spark` + Role/RoleBinding `spark-driver`) | pods/services/configmaps/PVC и pods/log в namespace `tenant` |
| `singleuser.networkPolicy.ingress` на `7078/7079/4040` | экзекьюторы должны достучаться до драйвера (штатно открыт только 8888) |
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

```bash
cd images/singleuser-pyspark-iceberg
docker build -t registry.gitflic.ru/project/kmor76/platform/singleuser-pyspark-iceberg:0.2.0 .
docker login registry.gitflic.ru            # понадобятся креды (см. ниже)
docker push registry.gitflic.ru/project/kmor76/platform/singleuser-pyspark-iceberg:0.2.0
```

> Реестр и имя образа должны совпадать с `singleuser.image.name` в
> `deploy/tenant/values.yaml`. Тег в `values.yaml` — заменить на реальный после
> публикации.

Проверить образ локально до пуша:

```bash
docker run --rm -it registry.gitflic.ru/project/kmor76/platform/singleuser-pyspark-iceberg:0.2.0 \
  python3 -c "import pyspark, pyiceberg; print(pyspark.__version__, pyiceberg.__version__)"
```

### Креды реестра

Образ публикуется в GitFlic registry
(`registry.gitflic.ru/project/kmor76/platform/singleuser-pyspark-iceberg`). Креды не лежат в
репозитории. При первой публикации запросите их у владельца реестра и выполните
`docker login registry.gitflic.ru` (или настройте `imagePullSecret` в кластере,
если образ приватный — см. `common.imagePullSecret` в
`deploy/tenant/values.yaml`).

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

Endpoints/ключи — из конфигурации `deploy/argocd` (REST-метастор Iceberg и
SeaweedFS S3). В примере они задаются из переменных окружения с дефолтами-заглушками.