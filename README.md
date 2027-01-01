# OEE Monitor

[![CI](https://github.com/embedded26/oee-monitor/actions/workflows/ci.yml/badge.svg)](https://github.com/embedded26/oee-monitor/actions/workflows/ci.yml)
[![OpenSSF Scorecard](https://api.scorecard.dev/projects/github.com/embedded26/oee-monitor/badge)](https://scorecard.dev/viewer/?uri=github.com/embedded26/oee-monitor)
![Python](https://img.shields.io/badge/python-3.12%2B-blue)
![License](https://img.shields.io/badge/license-MIT-green)

A manufacturing-floor monitoring service that computes **Overall Equipment
Effectiveness (OEE = Availability x Performance x Quality)** for production
machines and lines from a stream of machine state changes and part-count
events -- no proprietary PLC/SCADA/MES integration required to run or demo it.

## The problem

OEE is the single most important number on a factory floor, but it is often
locked inside an expensive MES package, computed inconsistently between
shifts in a spreadsheet, or not computed at all. Getting it right requires
getting several things right at once: a real shift calendar (not just "24
hours a day"), correctly separating planned stoppages from failures, and
formulas that are actually unit-tested against hand-computed numbers.

## What this project does

- Ingests machine **state events** (`RUNNING` / `IDLE` / `DOWN` with a
  downtime reason code) and **part-count events** (good/reject) via a REST
  API.
- Computes **Availability, Performance, Quality and OEE** per machine and
  rolled up per line, over a shift, a day, or any custom range.
- Models a real **shift calendar**: multiple recurring shifts per line, plus
  recurring breaks and one-off planned-maintenance windows that reduce
  planned production time independent of machine state.
- Produces a **downtime Pareto** breakdown by reason code, and **MTBF/MTTR**
  from breakdown intervals.
- Runs a **rolling-window threshold rule engine** that raises and resolves
  "findings" (e.g. "Availability below 70% over the last 8 hours").
- **Explains a loss of OEE**: rebuilds the material flow of a line from PLC
  counters, splits the lost parts between the causes, traces each number to the
  readings behind it and replays the shift ([how](docs/explain/README.md),
  [measured results](docs/explain/results.md)).
- Ships a **full-day simulator** that generates a realistic day across three
  machines (shifts, changeovers, breakdowns, scrap) and prints a
  human-readable OEE report, so the math can be exercised with no hardware.

![A shift replayed: what each machine did, and what the line lost to which cause](docs/images/explain.png)

```mermaid
flowchart LR
    PLC[Machine state & count events] --> API[REST API]
    API --> ENGINE[OEE / Pareto / MTBF / findings engine]
    ENGINE --> DB[(PostgreSQL)]
    API --> DB
    DB --> DASH[Dashboards / BI / MES]
```

## Quick start

Requirements: Docker with Compose, Bash.

```bash
git clone https://github.com/embedded26/oee-monitor.git
cd oee-monitor
./entry.sh up        # generates .env with random secrets, builds and starts everything
./entry.sh seed      # registers a demo line, 3 machines, a 3-shift calendar and thresholds
./entry.sh demo      # simulates a shift with faults, explains it and prints a link to the replay
./entry.sh simulate  # (local, SQLite) generates a full simulated day and prints an OEE report
```

API docs: http://localhost:8004/docs (use `API_KEY` from `.env` with
**Authorize**).

## entry.sh commands

| Command | Description |
|---|---|
| `setup` | Create `.env` and a local virtualenv |
| `up` / `down` / `restart` / `ps` / `logs` | Manage the Docker stack |
| `seed` | Register a demo line, machines, shift calendar and thresholds |
| `demo` | Simulate a shift with faults and explain the loss |
| `factory` | Run a live simulated line behind the telemetry gateway |
| `simulate` | Run a full-day simulation locally and print an OEE report |
| `health` | Call the health endpoints |
| `dev` | Run the API locally with SQLite and auto-reload |
| `test` / `lint` / `format` | Quality checks |
| `backup` / `restore` | Write the database to a file, or replace it with one |
| `lock` | Update the pinned package versions |
| `clean` | Remove containers, stored data and caches |

## Project structure

```
├── src/oee_monitor/         Application code (API, services, DB models)
├── migrations/              Alembic database migrations
├── tests/                   Unit and integration tests
├── benchmarks/              Accuracy of the explanations
├── docs/                    Architecture, design, API, operations docs
├── docker/                  Container entrypoint
├── scripts/                 Demo seeding
├── docker-compose.yml       db, api
├── docker-compose.factory.yml  Live line and telemetry gateway
├── Dockerfile               Multi-stage, non-root image with health check
└── entry.sh                 Single entry point for all workflows
```

## Documentation

Start at [docs/README.md](docs/README.md): requirements, architecture, low-level
design (OEE formulas with worked examples), database (ER diagram), API,
deployment, testing, security and runbook, plus ADRs.

## Tech stack

Python 3.15, FastAPI, SQLAlchemy 2, Alembic, PostgreSQL 16, Docker, GitHub
Actions, pytest, ruff.

## License

MIT, see [LICENSE](LICENSE).
