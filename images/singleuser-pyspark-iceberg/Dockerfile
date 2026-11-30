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
#     classpath по умолчанию, REST-catalog работает без --packages;
#   * hadoop-aws + aws-java-sdk (S3A) — чтобы данные Iceberg лежали в S3-
#     совместимом warehouse (SeaweedFS из deploy/argocd).
# ==============================================================================

ARG BASE_IMAGE=quay.io/jupyterhub/k8s-singleuser-sample:4.3.5
FROM ${BASE_IMAGE}

# ---------- Версии стека (переопределяются через ARG) ------------------------
ARG PYSPARK_VERSION=3.5.1
ARG ICEBERG_VERSION=1.12.0
# major-версия Spark -> артефакт iceberg-spark-runtime-<major>_2.12
ARG SPARK_MAJOR=3.5
# Версии S3A/hadoop, согласованные со Spark 3.5 (bundled hadoop 3.3.4)
ARG HADOOP_AWS_VERSION=3.3.4
ARG AWS_SDK_BUNDLE_VERSION=1.12.262
ARG HADOOP_SHADED_GUAVA_VERSION=1.1.1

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

# ---------- Iceberg + S3A jars в jars/ установленного pyspark ----------------
# pip-пакет pyspark хранит SPARK_HOME внутри себя: каталог `jars/` лежит рядом
# с pyspark/__init__.py. Кладём туда рантайм-jar, чтобы он был в classpath Spark
# при каждом запуске SparkSession (без --packages в коде ноутбука).
RUN SPARK_JARS_DIR="$(python3 -c 'import os, pyspark; print(os.path.join(os.path.dirname(pyspark.__file__), "jars"))')" \
 && echo "Spark jars dir: ${SPARK_JARS_DIR}" \
 && M2_BASE=https://repo1.maven.org/maven2 \
 # Iceberg Spark runtime (классы каталога, в т.ч. типы catalog-rest)
 && curl -fsSL -o "${SPARK_JARS_DIR}/iceberg-spark-runtime-${SPARK_MAJOR}_2.12-${ICEBERG_VERSION}.jar" \
      "${M2_BASE}/org/apache/iceberg/iceberg-spark-runtime-${SPARK_MAJOR}_2.12/${ICEBERG_VERSION}/iceberg-spark-runtime-${SPARK_MAJOR}_2.12-${ICEBERG_VERSION}.jar" \
 # S3A: Hadoop-клиент для S3 (SeaweedFS S3-warehouse)
 && curl -fsSL -o "${SPARK_JARS_DIR}/hadoop-aws-${HADOOP_AWS_VERSION}.jar" \
      "${M2_BASE}/org/apache/hadoop/hadoop-aws/${HADOOP_AWS_VERSION}/hadoop-aws-${HADOOP_AWS_VERSION}.jar" \
 && curl -fsSL -o "${SPARK_JARS_DIR}/aws-java-sdk-bundle-${AWS_SDK_BUNDLE_VERSION}.jar" \
      "${M2_BASE}/com/amazonaws/aws-java-sdk-bundle/${AWS_SDK_BUNDLE_VERSION}/aws-java-sdk-bundle-${AWS_SDK_BUNDLE_VERSION}.jar" \
 && curl -fsSL -o "${SPARK_JARS_DIR}/hadoop-shaded-guava-${HADOOP_SHADED_GUAVA_VERSION}.jar" \
      "${M2_BASE}/org/apache/hadoop/thirdparty/hadoop-shaded-guava/${HADOOP_SHADED_GUAVA_VERSION}/hadoop-shaded-guava-${HADOOP_SHADED_GUAVA_VERSION}.jar" \
 && ls -1 "${SPARK_JARS_DIR}"

# ---------- Проверка ----------------------------------------------------------
RUN python3 -c "import pyspark, pyiceberg; print('pyspark', pyspark.__version__); print('pyiceberg', pyiceberg.__version__)"

# Назад к обычному пользователю (задаёт базовый образ).
USER ${NB_USER}