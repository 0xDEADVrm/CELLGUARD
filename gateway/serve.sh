#!/usr/bin/env sh
# Local development server for the CELLGUARD gateway (production uses php-fpm + nginx; see Dockerfile).
# `php artisan serve` cannot raise upload limits, so run PHP's built-in server directly.
cd "$(dirname "$0")/public" || exit 1
exec php -d upload_max_filesize=50M -d post_max_size=55M -d memory_limit=512M \
  -S "${HOST:-127.0.0.1}:${PORT:-8080}" ../vendor/laravel/framework/src/Illuminate/Foundation/resources/server.php
