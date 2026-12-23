#!/bin/bash
# Run CompoundOS on a server. Steps are explained in docs/DEPLOYMENT_RUNBOOK.md.
#
#   scripts/cloud.sh setup          Ask for the settings and write .env (once)
#   scripts/cloud.sh deploy         Build and start this version, or update to it
#   scripts/cloud.sh owner-key      Create the key you sign in with (once)
#   scripts/cloud.sh status         Show what is running and the newest backup
#   scripts/cloud.sh backup         Make an encrypted backup now
#   scripts/cloud.sh latest-backup  Write the newest encrypted backup to stdout
#   scripts/cloud.sh restore        Read a decrypted backup from stdin into an empty app
set -euo pipefail
cd "$(dirname "$0")/.."

fail() { echo "Stopped: $1" >&2; exit 1; }
setting() { sed -n "s/^$1=//p" .env | tail -1; }
# Input is closed so a container never swallows an answer meant for this script.
compose() { docker compose -f docker-compose.yml "$@" </dev/null; }
in_app() { compose run --rm -T --no-deps --entrypoint "$1" api "${@:2}"; }

setup() {
  [ ! -e .env ] || fail ".env already exists. Edit it instead."
  echo "Domain that points to this server, for example assets.example.com"
  read -r -p "> " domain
  [[ $domain =~ ^[a-z0-9]([a-z0-9-]*[a-z0-9])?(\.[a-z0-9]([a-z0-9-]*[a-z0-9])?)+$ ]] ||
    fail "enter the domain only, in lower case, without https://"
  echo "Public backup key made on your own computer. It starts with age1"
  read -r -p "> " recipient
  [[ $recipient =~ ^age1[a-z0-9]{58}$ ]] ||
    fail "that is not an age public key. Never enter the AGE-SECRET-KEY here."
  echo "Prices come from Yahoo Finance's public pages. Yahoo's terms may limit automated"
  echo "use. Without them there are no prices, net worth or recommendations."
  read -r -p "Have you checked the terms and want to use them? Type yes or no: " yahoo
  umask 077
  cat > .env <<END
CADDY_DOMAIN=$domain
COMPOUNDOS_PUBLIC_ORIGIN=https://$domain
DB_PASSWORD=$(openssl rand -hex 32)
COMPOUNDOS_BACKUP_AGE_RECIPIENT=$recipient
COMPOUNDOS_YAHOO_ACCESS_AUTHORIZED=$([ "$yahoo" = yes ] && echo 1 || echo 0)

# Email alerts (optional). Use an app password, not your mailbox password.
COMPOUNDOS_SMTP_HOST=
COMPOUNDOS_SMTP_PORT=587
COMPOUNDOS_SMTP_USER=
COMPOUNDOS_SMTP_PASSWORD=
COMPOUNDOS_ALERT_EMAIL=
END
  echo "Saved to .env. Next: scripts/cloud.sh deploy"
}

deploy() {
  [ -z "$(git status --porcelain --untracked-files=no)" ] || fail "some project files were changed here."
  echo "Building $GIT_SHA ..."
  compose build --quiet api web
  compose up -d --wait db
  local current target
  current=$(compose exec -T db psql -U compoundos -d compoundos -Atc \
    "SELECT CASE WHEN to_regclass('alembic_version') IS NULL THEN '' ELSE 'exists' END")
  [ -z "$current" ] || current=$(compose exec -T db psql -U compoundos -d compoundos -Atc \
    "SELECT version_num FROM alembic_version")
  target=$(in_app alembic heads | awk '{print $1; exit}')
  [ -n "$target" ] || fail "could not read the database version this build needs."
  if [ "$current" != "$target" ]; then
    if [ -n "$current" ]; then
      echo "The database changes from $current to $target. A backup is made first."
      read -r -p "Type yes to continue: " answer
      [ "$answer" = yes ] || fail "nothing was changed."
      compose stop api worker backup
      backup || fail "the backup failed, so the database was not changed. The app is stopped."
    fi
    in_app alembic upgrade head || fail "the database update failed. The app is stopped."
  fi
  compose up -d --wait
  local origin
  origin=$(setting COMPOUNDOS_PUBLIC_ORIGIN)
  for _ in $(seq 30); do
    if curl -fsS --max-time 5 "$origin/api/health" >/dev/null 2>&1; then
      echo "Running: $origin"
      return
    fi
    sleep 2
  done
  fail "the app started, but $origin does not answer. Check the domain and that ports 80 and 443 are open."
}

backup() {
  compose run --rm -T --no-deps --entrypoint python backup \
    -m apps.cli backup /app/backups "$(setting COMPOUNDOS_BACKUP_AGE_RECIPIENT)"
}

newest_backup() { compose exec -T backup sh -c 'ls -t /app/backups/*.age 2>/dev/null | head -1'; }

latest_backup() {
  local file
  file=$(newest_backup)
  [ -n "$file" ] || fail "there is no backup yet."
  compose exec -T backup cat "$file"
}

restore() {
  local count
  count=$(compose exec -T db psql -U compoundos -d compoundos -Atc \
    "SELECT to_regclass('household_profiles') IS NOT NULL")
  [ "$count" = f ] || count=$(compose exec -T db psql -U compoundos -d compoundos -Atc \
    "SELECT count(*) FROM household_profiles")
  [ "$count" = f ] || [ "$count" = 0 ] || fail "this app already has data. Restore only into a new, empty one."
  compose stop api worker backup
  # Start clean, so a backup from an older version does not mix with newer tables.
  compose exec -T db psql -q -U compoundos -d compoundos -v ON_ERROR_STOP=1 \
    -c "SET client_min_messages=warning" -c "DROP SCHEMA public CASCADE" -c "CREATE SCHEMA public"
  docker compose -f docker-compose.yml exec -T db pg_restore -U compoundos -d compoundos \
    --no-owner --single-transaction --exit-on-error ||
    fail "the backup could not be read. The app is still empty: run deploy, then try again."
  echo "Restored. Now run scripts/cloud.sh deploy to start the app."
}

status() {
  compose ps --all --format 'table {{.Service}}\t{{.Status}}'
  echo "Newest backup: $(newest_backup || true)"
}

if [ "${1:-}" = setup ]; then setup; exit; fi
case "${1:-}" in
  deploy | owner-key | status | backup | latest-backup | restore) ;;
  *) sed -n '2,11s/^# \{0,1\}//p' "$0"; exit 1 ;;
esac
[ -f .env ] || fail "run scripts/cloud.sh setup first."
GIT_SHA=$(git rev-parse HEAD)
BUILD_TIMESTAMP=$(date -u +%Y-%m-%dT%H:%M:%SZ)
export GIT_SHA BUILD_TIMESTAMP
case "$1" in
  deploy) deploy ;;
  owner-key) in_app python -m apps.api.bootstrap_key ;;
  status) status ;;
  backup) backup ;;
  latest-backup) latest_backup ;;
  restore) restore ;;
esac
