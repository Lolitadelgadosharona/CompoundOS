#!/bin/bash
# Run CompoundOS on this computer: API, scheduled-job worker and web app.
# Uses the PostgreSQL database "compoundos" on 127.0.0.1, not the Docker one.
# Everything listens on 127.0.0.1 only, because development mode has no login.
# Stop with Ctrl+C.
set -euo pipefail
cd "$(dirname "$0")/.."

fail() { echo "Cannot start: $1" >&2; exit 1; }
setting() { [ -f .env ] && sed -n "s/^$1=//p" .env | tail -1 || true; }

[ -x .venv/bin/python ] || fail "run 'python3.11 -m venv .venv && .venv/bin/pip install -r requirements-dev.txt' first."
[ -d frontend/node_modules ] || fail "run 'cd frontend && npm ci' first."
for port in 8000 3000; do
  ! lsof -nP -iTCP:$port -sTCP:LISTEN >/dev/null 2>&1 || fail "port $port is already in use."
done

user=$(setting POSTGRES_USER)
password=$(setting POSTGRES_PASSWORD)
export DATABASE_URL="postgresql+psycopg://${user:-compoundos}:${password:-local-development-only}@127.0.0.1:5432/compoundos"
export ENVIRONMENT=development PYTHONUNBUFFERED=1
export API_INTERNAL_URL=http://127.0.0.1:8000 NEXT_TELEMETRY_DISABLED=1

revision=$(.venv/bin/alembic current 2>/dev/null) || fail "the database on 127.0.0.1:5432 did not answer."
case "$revision" in
  *"(head)"*) ;;
  *) fail "the database needs a migration. Back it up, then run 'alembic upgrade head'." ;;
esac

echo "Building the web app..."
(cd frontend && npm run -s build >/dev/null) || fail "the web app did not build. Run 'cd frontend && npm run build' for details."

pids=()
stop() {
  trap - EXIT INT TERM
  kill "${pids[@]}" 2>/dev/null || true
  wait 2>/dev/null || true
}
trap stop EXIT
trap 'exit 0' INT TERM

.venv/bin/python -m uvicorn apps.api.main:app --host 127.0.0.1 --port 8000 --log-level warning & pids+=($!)
.venv/bin/python -m apps.cli worker & pids+=($!)
for _ in $(seq 60); do
  curl -sf http://127.0.0.1:8000/api/health >/dev/null && break
  sleep 0.5
done
curl -sf http://127.0.0.1:8000/api/health >/dev/null || fail "the API did not become ready."
(cd frontend && exec node_modules/.bin/next start -H 127.0.0.1 -p 3000) & pids+=($!)

echo "CompoundOS: http://127.0.0.1:3000/goals  (Ctrl+C to stop)"
while :; do
  for pid in "${pids[@]}"; do
    kill -0 "$pid" 2>/dev/null || { echo "A CompoundOS process stopped, so the rest will stop too." >&2; exit 1; }
  done
  sleep 2
done
