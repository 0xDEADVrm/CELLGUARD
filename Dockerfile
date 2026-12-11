# syntax=docker/dockerfile:1
# CELLGUARD v2 multi-target build:
#   web     — React SPA production build
#   engine  — Python scientific engine (FastAPI): private, no published port
#   gateway — Laravel 12 API gateway on PHP-FPM
#   edge    — nginx: serves the SPA and passes /api to the gateway (FastCGI)
FROM node:22-alpine AS web
WORKDIR /web
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY frontend/ ./
RUN npm run build

FROM python:3.13-slim AS engine
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1
WORKDIR /app/backend
COPY backend/requirements.txt ./
RUN pip install -r requirements.txt
COPY backend/app ./app
COPY backend/scripts ./scripts
RUN useradd --system --uid 10001 --home /app cellguard && mkdir -p /data && chown cellguard:cellguard /data
USER cellguard
EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s --retries=3 \
  CMD python -c "import urllib.request,sys; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8000/api/health').status==200 else 1)"
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", "--workers", "2"]

FROM composer:2 AS vendor
WORKDIR /gw
COPY gateway/composer.json gateway/composer.lock ./
RUN composer install --no-dev --no-scripts --no-autoloader --no-interaction --prefer-dist
COPY gateway/ ./
RUN rm -f .env && composer dump-autoload --optimize --classmap-authoritative --no-dev

FROM php:8.3-fpm-alpine AS gateway
# Official PHP images include sodium and Argon2 (password_hash PASSWORD_ARGON2ID).
RUN apk add --no-cache postgresql-libs \
 && apk add --no-cache --virtual .build postgresql-dev \
 && docker-php-ext-install pdo_pgsql opcache \
 && apk del .build \
 && addgroup -S -g 10001 cellguard && adduser -S -u 10001 -G cellguard cellguard
COPY deploy/php/cellguard.ini /usr/local/etc/php/conf.d/zz-cellguard.ini
COPY deploy/php/www.conf /usr/local/etc/php-fpm.d/zz-cellguard.conf
WORKDIR /var/www/gateway
COPY --from=vendor --chown=cellguard:cellguard /gw ./
RUN mkdir -p /data && chown cellguard:cellguard /data
USER cellguard
EXPOSE 9000
CMD ["sh", "-c", "php artisan config:cache && php artisan route:cache && exec php-fpm -F"]

FROM nginx:1.29-alpine AS edge
COPY deploy/nginx-edge.conf /etc/nginx/conf.d/default.conf
COPY --from=web /web/dist /srv/frontend
