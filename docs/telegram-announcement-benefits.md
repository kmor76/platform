**Lakehouse Platform: Data Mesh на Kubernetes**

Открытая платформа для построения lakehouse на Kubernetes из штатных open source компонентов: Iceberg, SeaweedFS, Keycloak, OpenLDAP, APISIX + OPA, JupyterHub, Apache Spark, StarRocks, ArgoCD.

Что внутри:
• один `core` — каталог Iceberg, S3, SSO и gateway
• изолированные `tenant`-окружения для доменов
• декларативный онбординг и RBAC через GitOps

Возможности платформы:
• self-service lakehouse для нескольких команд: изолированные домены, единый каталог и общая инфраструктура без ручной настройки
• единая точка входа и единный метастор: Spark и StarRocks работают с одними и теми же Iceberg-таблицами 
• управляемый доступ по группам и ролям: tenant-scoped RBAC и декларативный онбординг пользователей
• адаптация под корпоративный ИТ-ландшафт: AD вместо OpenLDAP, свой IdP, любой S3-совместимый storage
• GitOps-управление конфигурацией: тестируемые изменения и удобная работа с LLM
• быстрое развёртывание на любом Kubernetes; кластер поможет поднять соседний проект k8s-setup

Сделано с активным использованием ИИ: ~3 человеко-недели против 12 человеко-месяцев на аналогичное решение ранее.

В планах: датапродукты в GitOps, датаконтракты и датакаталог, DuckDB и Trino, мониторинг и биллинг API, TPC-DS, lakehouse on demand, MCP-сервер.

Репозиторий: https://github.com/kmor76/platform
Кластер: https://github.com/kmor76/k8s-setup

Контрибьютинг приветствуется!

#DataMesh #Lakehouse #Kubernetes #Iceberg #OpenSource #GitOps #DataEngineering
