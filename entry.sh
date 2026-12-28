#!/usr/bin/env bash
# Single entry point for oee-monitor.
# Usage: ./entry.sh <command>   (run ./entry.sh help for the list)
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$ROOT"
COMPOSE="docker compose"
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

ensure_venv() {
  if [[ ! -d "$VENV" ]]; then
    log "Creating virtualenv"
    python3 -m venv "$VENV"
    "$VENV/bin/pip" install -q --upgrade pip
    "$VENV/bin/pip" install -q -r requirements-dev.txt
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
  seed         Seed demo lines/machines/shifts via the API

Develop (local)
  dev          Run the API locally with auto-reload (SQLite)
  test         Run the test suite with coverage
  lint         Run ruff lint, format checks and mypy
  format       Auto-format the code
  lock         Regenerate the pinned requirements*.txt from requirements*.in (needs uv)

Maintenance
  clean        Stop the stack and remove volumes, caches and the virtualenv
EOF
}

cmd_setup()   { ensure_env; ensure_venv; log "Setup complete"; }
cmd_build()   { ensure_env; $COMPOSE build; }
cmd_up()      { ensure_env; $COMPOSE up -d --build; log "API: http://localhost:${API_PORT:-8004}/docs"; }
cmd_down()    { $COMPOSE down; }
cmd_restart() { $COMPOSE restart; }
cmd_logs()    { $COMPOSE logs -f "$@"; }
cmd_ps()      { $COMPOSE ps; }
cmd_migrate() { $COMPOSE exec api alembic upgrade head; }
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
cmd_lint()   { ensure_venv; ruff check src tests; ruff format --check src tests; mypy; }
cmd_lock() {
  command -v uv >/dev/null || die "uv is required: https://docs.astral.sh/uv/"
  local f; for f in requirements requirements-dev; do
    uv pip compile --quiet --universal --python-version 3.11 --generate-hashes "$f.in" -o "$f.txt" "$@"
  done
}
cmd_format() { ensure_venv; ruff check --fix src tests; ruff format src tests; }
cmd_clean()  {
  $COMPOSE down -v --remove-orphans 2>/dev/null || true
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
