#!/usr/bin/env bash
# Single entry point for oee-monitor.
# Usage: ./entry.sh <command>   (run ./entry.sh help for the list)
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$ROOT"
COMPOSE="docker compose"
FACTORY="docker compose -f docker-compose.yml -f docker-compose.factory.yml"
VENV="$ROOT/.venv"

log()  { printf '\033[1;34m[entry]\033[0m %s\n' "$*"; }
die()  { printf '\033[1;31m[error]\033[0m %s\n' "$*" >&2; exit 1; }

ensure_env() {
  if [[ ! -f .env ]]; then
    cp .env.example .env
    local key; key="$(python3 -c 'import secrets;print(secrets.token_hex(32))')"
    local pw;  pw="$(python3 -c 'import secrets;print(secrets.token_urlsafe(18))')"
    sed -i.bak "s/^API_KEY=.*/API_KEY=$key/; s/change-me/$pw/g" .env && rm -f .env.bak
    log "Created .env with generated secrets"
  fi
}

# The live factory needs two more secrets. An .env from an earlier version does not have them.
ensure_factory_env() {
  ensure_env
  local name
  for name in GATEWAY_API_KEY GATEWAY_DB_PASSWORD; do
    grep -qE "^$name=.+" .env || printf '%s=%s\n' "$name" "$(python3 -c 'import secrets;print(secrets.token_hex(24))')" >> .env
  done
}

# Includes the live factory if it has ever been started.
all_services() { if [[ -n "$(env_value GATEWAY_API_KEY)" ]]; then echo "$FACTORY"; else echo "$COMPOSE"; fi; }

env_value() { grep -E "^$1=" .env 2>/dev/null | tail -1 | cut -d= -f2-; }

ensure_venv() {
  # The copy of the package list is written last, so an install that was interrupted
  # or is out of date is repeated.
  local installed="$VENV/requirements-dev.txt"
  if ! cmp -s requirements-dev.txt "$installed"; then
    log "Installing Python packages into .venv"
    python3 -m venv "$VENV"
    "$VENV/bin/pip" install -q --upgrade pip
    "$VENV/bin/pip" install -q -r requirements-dev.txt
    cp requirements-dev.txt "$installed"
  fi
  # shellcheck disable=SC1091
  source "$VENV/bin/activate"
}

cmd_help() {
  cat <<'EOF'
Usage: ./entry.sh <command>

Setup
  setup        Create .env (with generated secrets) and a local virtualenv
  build        Build Docker images

Run (Docker)
  up           Start the full stack in the background
  down         Stop the stack
  restart      Restart the stack
  logs         Follow logs (optionally: ./entry.sh logs <service>)
  ps           Show container status
  migrate      Apply database migrations inside the api container
  health       Query the API health endpoints
  simulate     Run a full-day simulation and print an OEE report
  demo         Start the stack, simulate a shift with faults and explain it
  factory      Start the stack with a live simulated line behind the telemetry gateway
  seed         Seed demo lines/machines/shifts via the API

Develop (local)
  dev          Run the API locally with auto-reload (SQLite)
  test         Run the test suite with coverage
  lint         Run ruff lint, format checks and mypy
  format       Auto-format the code
  lock         Regenerate the pinned requirements*.txt from requirements*.in (needs uv)

Maintenance
  backup       Write the database to a file (optionally: ./entry.sh backup <file>)
  restore      Replace the database with a backup: ./entry.sh restore <file>
  clean        Stop the stack and remove volumes, caches and the virtualenv
EOF
}

cmd_setup()   { ensure_env; ensure_venv; log "Setup complete"; }
cmd_build()   { ensure_env; $COMPOSE build; }
cmd_up()      { ensure_env; $COMPOSE up -d --build; log "API: http://localhost:${API_PORT:-8004}/docs"; }
cmd_demo()    {
  ensure_env; $COMPOSE up -d --build --wait
  local url; url="http://localhost:$(env_value API_PORT)"
  $COMPOSE exec -T -e PUBLIC_URL="$url" api python -m oee_monitor.plant.demo
  log "The page asks for the API key: it is API_KEY in .env"
}
cmd_factory() {
  ensure_factory_env; $FACTORY up -d --build
  log "Live line: http://localhost:$(env_value API_PORT)/explain (API_KEY is in .env)"
  log "Give it about 5 minutes, then choose the last few minutes as the period."
}
cmd_down()    { $(all_services) down; }
cmd_restart() { $COMPOSE restart; }
cmd_logs()    { $COMPOSE logs -f "$@"; }
cmd_ps()      { $COMPOSE ps; }
cmd_migrate() { $COMPOSE exec api alembic upgrade head; }
cmd_backup() {
  local file; file="${1:-backups/$(date +%Y-%m-%d_%H%M%S).dump}"
  mkdir -p "$(dirname "$file")"
  # -T: with a terminal attached, Docker changes bytes of the output and the backup is useless.
  $COMPOSE exec -T db sh -c 'pg_dump -U "$POSTGRES_USER" -Fc "$POSTGRES_DB"' > "$file.part"
  $COMPOSE exec -T db pg_restore --list < "$file.part" > /dev/null || die "The backup cannot be read"
  mv "$file.part" "$file"
  log "Backup written to $file"
}
# Loads the backup beside the current database and swaps the two only when that has worked.
cmd_restore() {
  local file="${1:-}"
  [[ -f "$file" ]] || die "Usage: ./entry.sh restore <file>"
  ensure_env
  $(all_services) stop
  $COMPOSE up -d --wait db
  $COMPOSE exec -T db sh -c '
    set -eu
    dropdb -U "$POSTGRES_USER" --if-exists restoring
    createdb -U "$POSTGRES_USER" restoring
    pg_restore -U "$POSTGRES_USER" -d restoring --exit-on-error --no-owner' < "$file"
  local kept; kept="before_restore_$(date +%Y%m%d_%H%M%S)"
  $COMPOSE exec -T -e KEPT="$kept" db sh -c '
    set -eu
    psql -U "$POSTGRES_USER" -d restoring -v ON_ERROR_STOP=1 -qc "SELECT 1 FROM alembic_version" > /dev/null
    psql -U "$POSTGRES_USER" -d postgres -v ON_ERROR_STOP=1 -q \
      -c "ALTER DATABASE \"$POSTGRES_DB\" RENAME TO $KEPT" \
      -c "ALTER DATABASE restoring RENAME TO \"$POSTGRES_DB\""'
  $(all_services) up -d   # the api applies newer migrations, if there are any
  log "Restored. The previous data is still in database $kept. When you no longer need it:"
  log "  docker compose exec db sh -c 'dropdb -U \"\$POSTGRES_USER\" $kept'"
}
cmd_health()  {
  local port; port="$(grep -E '^API_PORT=' .env 2>/dev/null | cut -d= -f2)"; port="${port:-8004}"
  curl -fsS "http://localhost:$port/health/live" && echo
  curl -fsS "http://localhost:$port/health/ready" && echo
}
cmd_dev() {
  ensure_env; ensure_venv
  export DATABASE_URL="sqlite:///./dev.db" PYTHONPATH="$ROOT/src"
  alembic upgrade head
  uvicorn oee_monitor.main:app --reload --port 8004
}
cmd_test() {
  ensure_venv
  mkdir -p reports
  PYTHONPATH="$ROOT/src" pytest --cov=src/oee_monitor --cov-report=term-missing \
    --cov-report=xml:reports/coverage.xml --junitxml=reports/junit.xml "$@"
}
cmd_lint()   { ensure_venv; ruff check src tests benchmarks scripts; ruff format --check src tests benchmarks scripts; mypy; }
cmd_lock() {
  command -v uv >/dev/null || die "uv is required: https://docs.astral.sh/uv/"
  local f; for f in requirements requirements-dev; do
    uv pip compile --quiet --universal --python-version 3.11 --generate-hashes "$f.in" -o "$f.txt" "$@"
  done
}
cmd_format() { ensure_venv; ruff check --fix src tests benchmarks scripts; ruff format src tests benchmarks scripts; }
cmd_clean()  {
  $(all_services) down -v --remove-orphans 2>/dev/null || true
  rm -rf .venv .pytest_cache .ruff_cache reports dev.db
  find . -name __pycache__ -type d -prune -exec rm -rf {} +
  log "Clean complete"
}
cmd_simulate() { ensure_env; ensure_venv; PYTHONPATH="$ROOT/src" DATABASE_URL="${DATABASE_URL_LOCAL:-sqlite:///./dev.db}" python -m oee_monitor.services.simulator; }
cmd_seed()     { ensure_env; local port key; port="$(grep -E '^API_PORT=' .env | cut -d= -f2)"; key="$(grep -E '^API_KEY=' .env | cut -d= -f2)"; API_URL="http://localhost:${port:-8004}" API_KEY="$key" python3 scripts/seed_demo.py; }

main() {
  local cmd="${1:-help}"; shift || true
  if declare -F "cmd_$cmd" >/dev/null; then
    "cmd_$cmd" "$@"
  else
    cmd_help; die "Unknown command: $cmd"
  fi
}
main "$@"
