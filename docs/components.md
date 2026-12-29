# Components and Modules

```
src/oee_monitor/
  config.py              Settings (env-driven), lru_cached
  logging_config.py       Structured JSON logging
  schemas.py               Pydantic request/response models and validation
  main.py                  FastAPI app factory, middleware, router wiring
  db/
    base.py                 SQLAlchemy DeclarativeBase
    session.py               Engine/session factory (SQLite or Postgres)
    models.py                 ORM models (see database.md)
  api/
    deps.py                   API-key auth dependency, DB session dependency
    routes/
      health.py                 Liveness/readiness
      lines.py                  Line + machine CRUD
      products.py                Product CRUD
      shifts.py                   Shift pattern + planned window CRUD
      events.py                    State-event / count-event ingestion
      oee.py                        OEE queries (machine, line)
      reliability.py                 Downtime Pareto, MTBF/MTTR
      findings.py                     Threshold rule CRUD, findings
      explain.py                      Signals, conditions, explanations, page
  services/
    calendar.py                Shift/planned-window interval arithmetic
    state_intervals.py          StateEvent rows -> concrete intervals
    oee.py                       The OEE engine (see low-level-design.md)
    downtime.py                   Pareto breakdown
    mtbf_mttr.py                   Reliability metrics
    findings.py                     Threshold rule evaluation
    simulator.py                     Full-day demo data + report
    signals.py                       Stores raw samples, derives state and count events
    explanations.py                  Connects the engine to the database
  explain/                 The engine. Knows neither the database nor the API
    signals.py               Counter wraps and restarts, silent machines
    timeline.py              Each second of each machine is in one state
    flow.py                  Parts between machines, rebuilt from the counters
    disturbances.py          What each machine did by itself
    twin.py                  Line model, replayed without any set of causes
    attribution.py           Shapley split
    engine.py                Runs the steps above
    replay.py                Follows a wait to its origin; data for the page
    certificate.py           Writes a result down with its evidence
    verify.py                Checks a certificate; imports none of the above
  plant/                   Simulated line for demo, tests and benchmark
  gateway_sync.py          Copies signals from the telemetry gateway
  purge.py                 Deletes old raw signals
  web/explain.html         The page
  timeutil.py               UTC-normalization helper (SQLite has no native tz)
```

## Dependency direction

```
api.routes.* --> services.* --> db.models
api.routes.* --> schemas (request/response shaping)
services.*   --> db.models, timeutil
main         --> api.routes.*, config, logging_config
services.explanations --> explain.*
explain.*    --> nothing else in the package; verify --> standard library only
plant.*      --> never explain.*, and the other way round (checked by a test)
```

Routes never touch the ORM directly for anything analytical -- they load the
relevant rows and hand them to a `services.*` function, which is the only
place OEE/downtime/reliability/findings arithmetic lives. This keeps the
math testable without spinning up the HTTP layer (see `tests/test_oee_math.py`,
`tests/test_calendar.py`, `tests/test_downtime_pareto.py`,
`tests/test_mtbf_mttr.py`, `tests/test_findings.py`), while `tests/test_api.py`
separately proves the same behaviour end to end through the API.

## Why `timeutil.as_utc` exists

SQLite has no native timezone-aware datetime type: SQLAlchemy's
`DateTime(timezone=True)` round-trips a value through SQLite as a naive
datetime, while PostgreSQL preserves it as timezone-aware. Every datetime
read back from the ORM in `services/state_intervals.py` is passed through
`as_utc`, which assumes a naive value is already UTC (true for everything
this service writes) before it is compared against or subtracted from an
explicitly UTC-aware query boundary. Without this, interval arithmetic would
raise `TypeError: can't compare offset-naive and offset-aware datetimes`
under SQLite but work under PostgreSQL -- exactly the kind of
backend-specific bug this project's test suite (which runs on SQLite) is
meant to catch before it reaches production (PostgreSQL).
