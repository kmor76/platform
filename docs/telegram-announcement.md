**Lakehouse Platform: Data Mesh на Kubernetes**

Открытое решение для lakehouse в парадигме Data Mesh на Kubernetes, собранное из штатных open source компонентов: Iceberg, SeaweedFS, Keycloak, OpenLDAP, APISIX + OPA, JupyterHub, StarRocks, ArgoCD.

Что внутри:
• один `core` — общий каталог Iceberg, S3, SSO и gateway; много изолированных `tenant`-окружений для доменов
• GitOps: тенанты, пользователи и права описываются декларациями в git, тестируются и легко меняются с помощью LLM
• быстрая адаптация под предприятие: AD вместо OpenLDAP, свой IdP, S3, Vault/TLS
• легко попробовать: подойдёт любой Kubernetes, а кластер поможет поднять соседний проект k8s-setup

Пока не production ready — нужны Vault, TLS, NetworkPolicy и т.д., — но это хороший вариант для пилота и демо. Сделано с активным использованием ИИ: ~3 человеко-недели против 12 человеко-месяцев на аналогичное решение ранее.

В планах: датапродукты в GitOps, дата-контракты и датакаталог, DuckDB и Trino, мониторинг и биллинг API, TPC-DS, lakehouse on demand, MCP-сервер.

Репозиторий: https://github.com/kmor76/platform
Кластер: https://github.com/kmor76/k8s-setup

Контрибьютинг приветствуется!

#DataMesh #Lakehouse #Kubernetes #Iceberg #OpenSource #GitOps #DataEngineering
