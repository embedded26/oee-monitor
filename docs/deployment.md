# Deployment and Infrastructure

## Deployment view

```mermaid
flowchart LR
    subgraph FLOOR["Plant floor"]
        GW[Edge gateway / HMI script<br/>pushes state & count events]
    end
    subgraph SRV["Server / cloud VM"]
        direction TB
        api
        db[(PostgreSQL volume)]
    end
    subgraph IT["Office network"]
        clients[Dashboards / MES / schedulers]
    end
    GW -- "443/tcp via reverse proxy" --> api
    api -- "443/tcp via reverse proxy" --> clients
    api -- SQL --> db
```

## Production checklist

1. Copy the repository (or pull the image from GHCR) to the target host.
2. `./entry.sh setup`, then edit `.env`: strong `API_KEY`, database password,
   `APP_ENV=production`.
3. Put the API behind a reverse proxy with TLS (nginx, Traefik or Caddy).
4. `./entry.sh up`, then `./entry.sh health`.
5. Register lines, machines, products and the shift calendar through the API
   (or adapt `scripts/seed_demo.py`).
6. Point the plant's event source (edge gateway, HMI script, MES connector)
   at `POST /machines/{id}/state-events` and `/count-events`.
7. Schedule `POST /findings/evaluate` (cron or a Kubernetes CronJob) at the
   cadence findings should be refreshed, e.g. every 15 minutes.
8. Schedule database backups.

## Images and releases

- CI builds the image on every push and validates the compose file.
- The `Release` workflow, started with a version, publishes `ghcr.io/<owner>/oee-monitor:vX.Y.Z`.

## Backups

```bash
./entry.sh backup                # writes the database to backups/<time>.dump
./entry.sh restore <file>        # stops the services, loads the file, starts them again
```

Run `backup` from cron and copy the files to another machine, together with `.env`: it holds the
passwords, and the backup does not. `restore` keeps the data it replaces in a second database and says
how to delete it. If the backup cannot be loaded, the current database stays as it is, and `./entry.sh up` starts the services
again. CI runs both commands on every change.

## Upgrades

```bash
git pull            # or update the image tag
./entry.sh build
./entry.sh up       # api runs migrations on start
./entry.sh health
```

Roll back by redeploying the previous tag and running
`alembic downgrade <revision>` if the release contained a migration.

## Scaling

| Load | Approach |
|---|---|
| High ingestion rate | Scale `api` replicas behind the proxy. Raw signals of one line are stored by one writer at a time |
| Many concurrent OEE queries over long windows | Read replica for reporting queries; or a materialized daily-rollup table (not shipped by default -- see [architecture.md](architecture.md#extensions)) |
| Very long event history | Partition `state_events`/`count_events` by month on PostgreSQL |

## Resource guidance

| Size | Machines | CPU / RAM | Disk (1 year of events) |
|---|---|---|---|
| Small | 1-10 | 1 vCPU / 1 GB | 5 GB |
| Medium | 10-50 | 2 vCPU / 2 GB | 25 GB |
