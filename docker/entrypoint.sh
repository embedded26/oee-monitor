#!/usr/bin/env sh
# Container entrypoint: run migrations, then start the requested role.
set -eu
ROLE="${1:-api}"
case "$ROLE" in
  api)
    # API_PORT in .env is the port on the host. The one in the container never changes.
    alembic upgrade head
    exec uvicorn oee_monitor.main:app --host 0.0.0.0 --port 8004 --proxy-headers
    ;;
  migrate)
    exec alembic upgrade head
    ;;
  *)
    exec "$@"
    ;;
esac
