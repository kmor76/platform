**Lakehouse Platform: Data Mesh на Kubernetes**

Открытая платформа для построения lakehouse на Kubernetes из штатных open source компонентов: Iceberg, SeaweedFS, Keycloak, OpenLDAP, APISIX + OPA, JupyterHub, Apache Spark, StarRocks, ArgoCD.

Что внутри:
• один `core` — каталог Iceberg, S3, SSO и gateway
• изолированные `tenant`-окружения для доменов
• декларативный онбординг и RBAC через GitOps

Зачем это нужно:
• быстро поднять self-service lakehouse для нескольких команд — без ручной настройки прав и инфраструктуры под каждый домен
• дать аналитикам и инженерам единый каталог и SSO: Spark и StarRocks работают с одними и теми же Iceberg-таблицами
• выдать доступ по группам и ролям без хардкода тенантов в политиках
• адаптировать платформу под корпоративный ландшафт: AD вместо OpenLDAP, свой IdP, любой S3
• легко менять конфигурацию с помощью LLM и тестировать изменения до применения
• попробовать на своём кластере: подойдёт любой Kubernetes, а поднять его поможет соседний проект k8s-setup

Сделано с активным использованием ИИ: ~3 человеко-недели против 12 человеко-месяцев на аналогичное решение ранее.

В планах: датапродукты в GitOps, дата-контракты и датакаталог, DuckDB и Trino, мониторинг и биллинг API, TPC-DS, lakehouse on demand, MCP-сервер.

Репозиторий: https://github.com/kmor76/platform
Кластер: https://github.com/kmor76/k8s-setup

Контрибьютинг приветствуется!

#DataMesh #Lakehouse #Kubernetes #Iceberg #OpenSource #GitOps #DataEngineering
