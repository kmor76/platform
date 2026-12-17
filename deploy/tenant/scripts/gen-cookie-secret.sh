#!/bin/sh
# Генерация cookie-secret для oauth2-proxy.
#
# Требование oauth2-proxy (pkg/encryption.SecretBytes): строка либо декодируется
# из base64url (без padding) в 16/24/32 байта, либо берётся как есть и должна
# иметь длину 16/24/32 байта. Простое `openssl rand -base64 32` даёт 44 символа
# с '+', '/' и '=' — это не base64url и не 32 байта, и oauth2-proxy падает с
# "cookie_secret must be 16, 24, or 32 bytes to create an AES cipher".
#
# Здесь — 32 случайных байта в base64url без padding: 43 символа, декодируется
# обратно в 32 байта.
openssl rand -base64 32 | tr '+/' '-_' | tr -d '='
