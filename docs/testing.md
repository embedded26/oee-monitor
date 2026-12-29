# Testing Strategy

## Pyramid

```mermaid
flowchart TB
    E2E["End-to-end (manual)<br/>./entry.sh up + seed + simulate"]
    INT["Integration tests<br/>API (FastAPI TestClient) with SQLite"]
    UNIT["Unit tests<br/>OEE math, calendar, Pareto, MTBF/MTTR, findings"]
    E2E --> INT --> UNIT
```

| Level | Files | What is covered |
|---|---|---|
| Unit | `test_oee_math.py`, `test_calendar.py`, `test_downtime_pareto.py`, `test_mtbf_mttr.py`, `test_findings.py`, `test_simulator.py` | Every OEE/Availability/Performance/Quality formula against hand-computed expected values; shift/break interval arithmetic including overnight shifts; Pareto totals and ordering; MTBF/MTTR with and without failures; threshold rule open/resolve lifecycle; a full simulated day stays within sane bounds |
| Unit | `tests/explain/` | Each step of the engine, one test per kind of fault, forged certificates, shifts that once got a wrong answer |
| Unit | `test_plant.py`, `test_gateway_sync.py` | The simulated line (no part is lost), Modbus answers, resuming after an outage |
| Integration | `test_explain_api.py` | Samples to explanation, certificate, trace and the older reports |
| Integration | `test_api.py` | Auth, CRUD, validation, conflict handling, the ingest -> OEE query round trip, downtime/reliability endpoints, threshold rule + findings endpoints, shift calendar endpoints |
| End-to-end | `./entry.sh up && ./entry.sh seed && ./entry.sh simulate` | Full stack against PostgreSQL, demo data seeded through the real HTTP API |

## Running

```bash
./entry.sh test                 # pytest with coverage, JUnit XML in reports/
./entry.sh test -k oee_math     # subset
./entry.sh lint                 # ruff lint + format check
```

Tests use a temporary SQLite database created fresh for every test (see
`tests/conftest.py::fresh_db`), so they need no external services and run in
about a minute.

## Why the OEE math tests matter most

OEE arithmetic is this project's entire value proposition, so
`test_oee_math.py` states each expected number in a comment next to the
assertion, computed independently of the implementation (see
[low-level-design.md](low-level-design.md) for the full worked examples):
continuous running with no downtime, a single breakdown interval, a
Performance-capped-at-100% edge case, zero planned time / zero count safety,
and a two-machine line rollup that proves `OEE = Availability * Performance
* Quality` still holds after aggregation, not just per machine.

## How explanations are tested

The engine must not be graded by a copy of itself. `oee_monitor.plant` simulates single parts and shares
no code with the engine, which a test enforces. The true loss of a fault is what the plant makes more when it runs
again, with the same random numbers, without that fault.

`benchmarks/attribution.py` compares the two over many random lines and faults. Seeds below 10000 were
used while writing the engine; [results.md](explain/results.md) uses only seeds from 10000 on.

## End-to-end verification

1. `./entry.sh up && ./entry.sh seed`
2. `./entry.sh simulate` runs a full simulated day locally and prints a
   per-machine and line-rollup OEE report -- Availability/Performance/Quality
   should all be in `[0, 1]`, `OEE` should equal their product, and the
   downtime Pareto for each machine (query the API after seeding real events,
   or inspect the simulator's own events) should sum to its reported down
   time.
3. `curl -H "X-API-Key: $API_KEY" "$API_URL/oee/lines/1?day=2026-11-02"` shows
   the line rollup through the real HTTP API.

## CI

`.github/workflows/ci.yml` runs lint and tests on every push / pull request,
uploads JUnit and coverage reports, builds the Docker image and validates the
compose file.

## Simulated equipment

CI starts the factory stack: a simulated line, read over Modbus by the telemetry gateway. It passes when the
service names the breakdown of the filler as a cause of lost parts.

## PostgreSQL

The suite uses SQLite by default. CI also runs it on PostgreSQL 16, the deployed database,
and checks that the migrations match the models. To do the same locally, point
`TEST_DATABASE_URL` at an empty throwaway database, because the tests drop every table:

```bash
TEST_DATABASE_URL=postgresql+psycopg://user:pass@localhost:5432/scratch ./entry.sh test
```
