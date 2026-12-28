# Requirements

## Problem statement

Manufacturing lines need a single, trustworthy number -- Overall Equipment
Effectiveness (OEE) -- that tells operations whether a machine or line is
losing capacity to availability (stoppages), performance (slow cycles, minor
stops) or quality (scrap/rework), and why. Most plants either have no
automated OEE calculation at all, or have one buried inside a proprietary
MES/SCADA package that is expensive to extend and difficult to validate. This
project provides an independent, open, auditable OEE engine with a REST API,
a shift calendar, downtime Pareto/reliability analysis, and threshold-based
alerting, built the way a real plant's instrumentation would feed it: a
stream of machine state changes and part-count events, with no proprietary
PLC/SCADA dependency required to run or demo it.

## Functional requirements

1. **Ingestion** -- accept machine state-change events (RUNNING, IDLE, DOWN
   with a reason code) and part-count events (good/reject counts) via a REST
   API, each timestamped.
2. **OEE calculation** -- compute Availability, Performance, Quality and OEE
   per machine and rolled up per line, for an arbitrary date range, a
   specific shift, or a specific calendar day.
3. **Shift calendar** -- support multiple recurring shift patterns per line
   (e.g. three 8-hour shifts) and planned break/maintenance windows that
   reduce planned production time, independent of machine state.
4. **Downtime analysis** -- a Pareto-style breakdown of downtime by reason
   code (total time, occurrence count, share of total) over a period, with an
   optional top-N limit.
5. **Reliability metrics** -- Mean Time Between Failures (MTBF) and Mean Time
   To Repair (MTTR) computed from DOWN-state intervals.
6. **Alerting** -- configurable per-machine threshold rules (e.g. "alert if
   Availability drops below 70% over a trailing 8-hour window") evaluated on
   demand, producing and resolving "finding" records.
7. **Master data** -- CRUD for lines, machines (with an ideal cycle time),
   products (with their own ideal cycle time), shift patterns and planned
   windows.
8. **Demo path with no real PLC/SCADA required** -- a simulator that
   generates a full, realistic day of events (three shifts, breakdowns,
   changeovers, varying quality) and prints a human-readable OEE report, so
   the formulas can be exercised and sanity-checked end to end.

9. **Explanation** -- split the lost output of a line between its causes, trace each number to the PLC
   readings behind it, and let a separate program check the result (see
   [explain/README.md](explain/README.md)).

## Non-functional requirements

- **Correctness over cleverness.** OEE math is the product's entire value;
  every formula is unit-tested against hand-computed expected values (see
  [low-level-design.md](low-level-design.md) and `tests/test_oee_math.py`).
- **Auditability.** All inputs (state events, count events, calendar
  definitions) are immutable, append-only facts; OEE results are always
  derived, never stored, so there is never a stale pre-computed number to
  distrust.
- **Portability.** SQLite for local development/tests, PostgreSQL in
  production, via the same SQLAlchemy models and Alembic migrations.
- **Statelessness.** The API process holds no in-memory state; it can be
  scaled horizontally behind a load balancer.
- **Security.** All non-health endpoints require an API key; see
  [security.md](security.md).
- **Observability.** Structured JSON logs with request IDs; `/health/live`
  and `/health/ready` for container orchestration.

## Out of scope

- Real-time PLC/SCADA/OPC-UA connectivity (left to an edge gateway such as
  this portfolio's `industrial-telemetry-gateway`, from which an optional sync
  copies the signals).
- A full dashboard UI, apart from the page that replays an explanation (the API is designed to be dashboard-agnostic;
  Grafana or a custom frontend can consume it).
- Multi-tenant authentication/authorization (a single shared API key is used,
  matching the other services in this portfolio; see
  [security.md](security.md) for how to extend this).
