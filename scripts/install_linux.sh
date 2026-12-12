#!/usr/bin/env bash
# CELLGUARD local install for Kali / Debian / Ubuntu. Idempotent: safe to run again after `git pull`.
# It installs dependencies and builds the dashboard; it does NOT create accounts (run `python -m app.setup`).
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
need=()
for c in python3 php composer node npm; do command -v "$c" >/dev/null || need+=("$c"); done
python3 -c 'import sys; sys.exit(sys.version_info < (3, 11))' 2>/dev/null || need+=("python3>=3.11")
if [ ${#need[@]} -gt 0 ]; then
  echo "Missing: ${need[*]}"
  echo "Suggested: sudo apt install -y python3 python3-venv php8.3-cli php8.3-sqlite3 php8.3-pgsql php8.3-mbstring php8.3-xml php8.3-curl php8.3-intl composer nodejs npm"
  read -r -p "Run that apt command now? [y/N] " a
  if [[ "$a" =~ ^[Yy]$ ]]; then
    sudo apt update && sudo apt install -y python3 python3-venv php8.3-cli php8.3-sqlite3 php8.3-pgsql php8.3-mbstring \
      php8.3-xml php8.3-curl php8.3-intl composer nodejs npm
  else
    exit 1
  fi
fi
echo "== engine (Python)"
cd "$ROOT/backend"
[ -d .venv ] || python3 -m venv .venv
.venv/bin/pip install -q --upgrade pip
.venv/bin/pip install -q -r requirements.txt
echo "== gateway (Laravel)"
cd "$ROOT/gateway"
composer install --no-interaction --no-dev --prefer-dist -q
[ -f .env ] || { cp .env.example .env; php artisan key:generate -q; }
echo "== dashboard (React)"
cd "$ROOT/frontend"
npm ci --silent && npm run build --silent
echo "== database schema"
cd "$ROOT/backend"
if .venv/bin/python -m app.setup --migration-status 2>/dev/null | grep -q applied; then
  .venv/bin/python -m app.setup --migrate
  echo "Existing installation upgraded (data kept)."
else
  echo "Fresh install: create the administrator with"
  echo "  cd backend && source .venv/bin/activate && python -m app.setup --admin admin"
fi
cat <<MSG

Start (two terminals):
  cd $ROOT/backend && source .venv/bin/activate && uvicorn app.main:app --port 8000
  cd $ROOT/gateway && HOST=0.0.0.0 ./serve.sh        # HOST=0.0.0.0 only if a phone on your Wi-Fi must reach it
Open http://127.0.0.1:8080
MSG
