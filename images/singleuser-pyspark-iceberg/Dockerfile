# ==============================================================================
# Singleuser-образ JupyterHub: PySpark + Apache Iceberg (REST catalog).
#
# Базой берём ТОТ ЖЕ singleuser-образ, что использует tenant-чарт
# (quay.io/jupyterhub/k8s-singleuser-sample:4.3.5). Это критично: версия
# jupyterhub в singleuser обязана совпадать с hub-образом, иначе ноутбуки
# падают с redirect-loop / 403 (см. deploy/tenant/README.md).
#
# Что добавляем поверх базы:
#   * OpenJDK 17 (Spark 3.5 поддерживает Java 8/11/17);
#   * pip-пакет pyspark (2.12 artifacts) — локальный SparkSession в ноутбуках;
#   * pyiceberg — Python-клиент Iceberg;
#   * iceberg-spark-runtime в jars/ pyspark (каталог Spark) — включён в
#     classpath по умолчанию, REST-catalog работает без --packages. Внутри него
#     уже есть org.apache.iceberg.aws.s3.S3FileIO (нативный S3-клиент Iceberg);
#   * AWS SDK v2 (bundle + url-connection-client) — runtime-классы software.
#     amazon.awssdk, которые нужны S3FileIO для работы с S3-совместимым
#     warehouse (SeaweedFS из deploy/core). Hadoop S3A-клиент не используем;
#   * Dremio AuthManager for Apache Iceberg — альтернативный OAuth2 AuthManager,
#     который умеет обновлять access-token через refresh_token grant (штатный
#     OAuth2Manager Iceberg умеет только client_credentials/token exchange).
#     Нужен для каталога за APISIX/OPA с JWT Keycloak: см.
#     examples/iceberg-rest-jwt-authmgr.ipynb.
# ==============================================================================

ARG BASE_IMAGE=quay.io/jupyterhub/k8s-singleuser-sample:4.3.5
FROM ${BASE_IMAGE}

# ---------- Версии стека (переопределяются через ARG) ------------------------
ARG PYSPARK_VERSION=3.5.1
ARG ICEBERG_VERSION=1.12.0
# major-версия Spark -> артефакт iceberg-spark-runtime-<major>_2.12
ARG SPARK_MAJOR=3.5
# AWS SDK v2, против которого собран Iceberg 1.12.0 (awssdk-bom=2.54.17)
ARG AWSSDK_VERSION=2.54.17
# Dremio AuthManager for Apache Iceberg (uber-jar, зависимости зашэйдены).
ARG AUTHMGR_VERSION=1.3.0

ENV JAVA_VERSION=17
ENV JAVA_HOME=/usr/lib/jvm/java-17-openjdk-amd64
ENV PATH=${JAVA_HOME}/bin:${PATH}

# Базовый singleuser образ заканчивается на USER jovyan (NB_USER). Для apt/pip
# нужен root — переключаемся на время установки, затем возвращаем чувака обратно.
USER root

# ---------- JVM (нужна Spark) -------------------------------------------------
RUN apt-get update \
 && apt-get install -y --no-install-recommends \
      openjdk-17-jdk-headless \
      curl \
 && rm -rf /var/lib/apt/lists/* \
 && java -version

# ---------- PySpark + PyIceberg в conda-окружение базового образа -------------
RUN python3 -m pip install --no-cache-dir \
      pyspark==${PYSPARK_VERSION} \
      pyiceberg==0.12.0

# ---------- Iceberg + AWS SDK v2 jars в jars/ установленного pyspark ---------
# pip-пакет pyspark хранит SPARK_HOME внутри себя: каталог `jars/` лежит рядом
# с pyspark/__init__.py. Кладём туда рантайм-jar, чтобы он был в classpath Spark
# при каждом запуске SparkSession (без --packages в коде ноутбука).
#
# S3FileIO (org.apache.iceberg.aws.s3.S3FileIO) уже внутри iceberg-spark-runtime,
# но он использует классы software.amazon.awssdk.* — их добавляем отдельно
# (bundle = весь AWS SDK v2; url-connection-client = HTTP-клиент по умолчанию).
RUN SPARK_JARS_DIR="$(python3 -c 'import os, pyspark; print(os.path.join(os.path.dirname(pyspark.__file__), "jars"))')" \
 && echo "Spark jars dir: ${SPARK_JARS_DIR}" \
 && M2_BASE=https://repo1.maven.org/maven2 \
 # Iceberg Spark runtime (классы каталога, в т.ч. типы catalog-rest и S3FileIO)
 && curl -fsSL -o "${SPARK_JARS_DIR}/iceberg-spark-runtime-${SPARK_MAJOR}_2.12-${ICEBERG_VERSION}.jar" \
      "${M2_BASE}/org/apache/iceberg/iceberg-spark-runtime-${SPARK_MAJOR}_2.12/${ICEBERG_VERSION}/iceberg-spark-runtime-${SPARK_MAJOR}_2.12-${ICEBERG_VERSION}.jar" \
 # AWS SDK v2 (runtime для нативного S3-клиента Iceberg — S3FileIO)
 && curl -fsSL -o "${SPARK_JARS_DIR}/awssdk-bundle-${AWSSDK_VERSION}.jar" \
      "${M2_BASE}/software/amazon/awssdk/bundle/${AWSSDK_VERSION}/bundle-${AWSSDK_VERSION}.jar" \
 && curl -fsSL -o "${SPARK_JARS_DIR}/url-connection-client-${AWSSDK_VERSION}.jar" \
      "${M2_BASE}/software/amazon/awssdk/url-connection-client/${AWSSDK_VERSION}/url-connection-client-${AWSSDK_VERSION}.jar" \
 && ls -1 "${SPARK_JARS_DIR}"

# ---------- Dremio AuthManager: отдельный (маленький) слой ---------------------
# Отдельный RUN, а не тот же, что выше: иначе правка jar'а перезаписывает
# многогигабайтные слои образа и ломает push в реестр с квотой.
#
# OAuth2 AuthManager с обновлением access-token через refresh_token grant
# (см. examples/iceberg-rest-jwt-authmgr.ipynb). org.apache.iceberg и Apache
# HttpClient в бандл не входят (excluded) — берутся из iceberg-spark-runtime;
# nimbus/smallrye зашэйдены.
RUN SPARK_JARS_DIR="$(python3 -c 'import os, pyspark; print(os.path.join(os.path.dirname(pyspark.__file__), "jars"))')" \
 && curl -fsSL -o "${SPARK_JARS_DIR}/authmgr-oauth2-runtime-${AUTHMGR_VERSION}.jar" \
      "https://repo1.maven.org/maven2/com/dremio/iceberg/authmgr/authmgr-oauth2-runtime/${AUTHMGR_VERSION}/authmgr-oauth2-runtime-${AUTHMGR_VERSION}.jar" \
 && ls -l "${SPARK_JARS_DIR}/authmgr-oauth2-runtime-${AUTHMGR_VERSION}.jar"

# ---------- Проверка ----------------------------------------------------------
RUN python3 -c "import pyspark, pyiceberg; print('pyspark', pyspark.__version__); print('pyiceberg', pyiceberg.__version__)"
# AuthManager должен реально резолвиться из jars/ (иначе ошибка всплывёт только в ноутбуке).
RUN SPARK_JARS_DIR="$(python3 -c 'import os, pyspark; print(os.path.join(os.path.dirname(pyspark.__file__), "jars"))')" \
 && python3 - "${SPARK_JARS_DIR}/authmgr-oauth2-runtime-${AUTHMGR_VERSION}.jar" <<'PY'
import sys, zipfile
jar = sys.argv[1]
with zipfile.ZipFile(jar) as z:
    name = "com/dremio/iceberg/authmgr/oauth2/OAuth2Manager.class"
    assert name in z.namelist(), f"{name} not found in {jar}"
print("authmgr OK:", jar)
PY

# Назад к обычному пользователю (задаёт базовый образ).
USER ${NB_USER}