# Docker and Environment Setup

## Prerequisites

Docker Engine 24+ with the Compose plugin, Bash, Python 3.12+ (only for local
development outside Docker).

## Quick start

```bash
./entry.sh up        # creates .env with random secrets, builds and starts the stack
./entry.sh migrate    # apply migrations (also runs automatically on container start)
./entry.sh seed       # registers a demo line, machines, shift calendar and threshold rules
```

Open http://localhost:8004/docs and use the `API_KEY` from `.env`.

## Image

The `Dockerfile` is multi-stage:

1. **builder** -- installs dependencies into `/opt/venv`.
2. **runtime** -- copies only the virtualenv and source, runs as non-root user
   `app`, exposes port 8004 and defines a `HEALTHCHECK` against
   `/health/live`.

`docker/entrypoint.sh` runs `alembic upgrade head` before starting Uvicorn
(`api`), or just runs `alembic upgrade head` and exits (`migrate`), or execs
any other command passed to it.

## Compose services

| Service | Image | Ports | Health check |
|---|---|---|---|
| db | postgres:16-alpine | -- | `pg_isready` |
| api | local build | 8004 | `/health/live` |

`./entry.sh factory` adds the services of `docker-compose.factory.yml`:

| Service | Image | What it does |
|---|---|---|
| plant | local build | Simulated line, readable over Modbus TCP on port 5020 inside the network |
| gateway-db, gateway-api, gateway-worker | postgres, `industrial-telemetry-gateway` | Polls the plant and keeps the history |
| setup | local build | Registers the line here and in the gateway, then exits |
| sync | local build | Copies new signals from the gateway into this service |

The API itself needs no worker service (see [ADR-0003](adr/0003-no-separate-worker-process.md)):
every calculation is a pure, on-demand read computed at request time. The
full-day simulator (`./entry.sh simulate`) runs locally against SQLite rather
than as a long-lived container service, since it is a one-shot demo/report
generator, not something that should run continuously in production.

## Environment variables

| Variable | Default | Description |
|---|---|---|
| `APP_ENV` | development | Free-form environment name |
| `LOG_LEVEL` | INFO | DEBUG, INFO, WARNING, ERROR |
| `API_PORT` | 8004 | Host port for the API |
| `API_KEY` | -- | Required `X-API-Key` header value for every non-health endpoint (min 8 chars) |
| `POSTGRES_USER` / `POSTGRES_PASSWORD` / `POSTGRES_DB` | -- | Database credentials |
| `DATABASE_URL` | built in compose | SQLAlchemy URL (`sqlite:///...` for local dev) |
| `GATEWAY_URL`, `GATEWAY_API_KEY` | -- | Telemetry gateway to copy signals from; only used by the sync |
| `GATEWAY_INTERVAL_S` | 5.0 | Seconds between two rounds of the sync |
| `SIGNAL_RETENTION_DAYS` | 0 (90 in `.env.example`) | Days to keep raw signals, 0 for ever; see [database.md](database.md#retention) |
| `GATEWAY_DB_PASSWORD` | -- | Database password of the gateway in `docker-compose.factory.yml` |
| `GATEWAY_IMAGE` | released image | Use another build of the gateway |
| `ROLLING_WINDOW_HOURS` | 8.0 | Default window used when seeding threshold rules |
| `DEFAULT_OEE_THRESHOLD` | 0.60 | Default OEE alert threshold used by the seed script |
| `DEFAULT_AVAILABILITY_THRESHOLD` | 0.70 | Default Availability alert threshold used by the seed script |

`./entry.sh setup` (or `up`) copies `.env.example` to `.env` and replaces
placeholder secrets with random values. `.env` is git-ignored.
