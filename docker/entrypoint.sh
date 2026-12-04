#!/usr/bin/env sh
# Container entrypoint: run migrations, then start the requested role.
set -eu
ROLE="${1:-api}"
case "$ROLE" in
  api)
    alembic upgrade head
    exec uvicorn oee_monitor.main:app --host 0.0.0.0 --port "${API_PORT:-8004}" --proxy-headers
    ;;
  migrate)
    exec alembic upgrade head
    ;;
  *)
    exec "$@"
    ;;
esac
