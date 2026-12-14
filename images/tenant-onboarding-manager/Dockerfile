# ==============================================================================
# tenant-onboarding-manager
#
# Небольшой CronJob-контроллер, который по лейблу namespace находит тенантов
# и идемпотентно создаёт для них LDAP-группы, S3-бакеты, IAM-группы/policy и
# Iceberg namespaces.
#
# Образ не содержит секретов и шаблонов policy: они приходят из Secret и
# ConfigMap, которые рендерит umbrella-чарт deploy/core.
# ==============================================================================

FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1

WORKDIR /app

# ca-certificates нужны, если S3/Iceberg/Keycloak когда-нибудь окажутся за HTTPS.
RUN apt-get update \
    && apt-get install -y --no-install-recommends ca-certificates \
    && rm -rf /var/lib/apt/lists/*

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY app ./app

# readOnlyRootFilesystem в CronJob: pycache не пишем, /tmp не нужен.
USER 65532:65532

ENTRYPOINT ["python", "-m", "app.main"]
