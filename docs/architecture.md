# System Architecture (High-Level Design)

## Context

```mermaid
flowchart LR
    subgraph FLOOR["Plant floor"]
        PLC1[PLC / machine controller<br/>press-1]
        PLC2[PLC / machine controller<br/>press-2]
        PLC3[PLC / machine controller<br/>welder-1]
        SIM[Simulator<br/>demo / test only]
    end
    subgraph SVC["OEE Monitor (this project)"]
        API[REST API]
        ENGINE[OEE / downtime / reliability<br/>/ findings engine]
        DB[(PostgreSQL)]
    end
    subgraph CONSUMERS["Consumers"]
        DASH[Dashboards / BI]
        MES[MES / ERP]
        ALERT[Alert routing]
    end
    PLC1 -- "state & count events" --> API
    PLC2 -- "state & count events" --> API
    PLC3 -- "state & count events" --> API
    SIM -. "demo data" .-> API
    API --> DB
    ENGINE --> DB
    API --> ENGINE
    DASH -- "OEE / Pareto / MTBF queries" --> API
    MES --> API
    ENGINE -- "findings" --> ALERT
```

A real deployment receives state and count events from an edge gateway (for
example this portfolio's `industrial-telemetry-gateway`, translating Modbus
registers into these events) or directly from a line-side PLC/HMI script.
With `gateway_sync`, the raw signals of that gateway are copied as well, and the
events are derived from them.
This project never talks to a PLC itself -- it only ingests the two event
streams and computes from them, which keeps it independent of any specific
field-bus technology.

## Containers

```mermaid
flowchart TB
    subgraph compose["docker compose"]
        api["api<br/>FastAPI + Uvicorn<br/>:8004"]
        db[("db<br/>PostgreSQL 16")]
    end
    api -- "SQL" --> db
```

| Container | Responsibility | Scales |
|---|---|---|
| `api` | Ingestion, master data, OEE/downtime/reliability/findings queries, Alembic migrations on startup | Horizontally (stateless) |
| `db` | Events, master data and shift calendar storage | Vertically; read replicas for reporting |

The API has no background work: every calculation in this service is a
pure, on-demand read-time aggregation over immutable event rows (see
[low-level-design.md](low-level-design.md)), so there is nothing to run on a
timer except the optional findings evaluation, which is itself just another
API call (`POST /findings/evaluate`) that a scheduler (cron, Kubernetes
CronJob) can trigger as often as desired.

## Machine state model

```mermaid
stateDiagram-v2
    [*] --> RUNNING
    RUNNING --> DOWN : stoppage (reason code required)
    DOWN --> RUNNING : repaired / resumed
    RUNNING --> IDLE : starved / waiting, no reason code
    IDLE --> RUNNING : resumed
    IDLE --> DOWN : escalates to a logged stoppage
    DOWN --> DOWN : reason code corrected
    note right of DOWN
      reason_code one of:
      changeover, breakdown,
      no_material, planned_maintenance,
      operator_break, other
    end note
```

A machine is always in exactly one state, and the *interval* a `StateEvent`
covers is implicit: from its own timestamp to the timestamp of the next
event for that machine (see `services/state_intervals.py`). This avoids ever
having to reconcile an explicit "end" timestamp with the next event's
"start".

## Sequence: an OEE query

```mermaid
sequenceDiagram
    autonumber
    participant C as Client
    participant API as FastAPI route
    participant CAL as Shift calendar service
    participant SI as State-interval service
    participant DB as PostgreSQL
    participant OEE as OEE engine

    C->>API: GET /oee/machines/{id}?start&end
    API->>DB: load Machine (+ Line, shift patterns, planned windows)
    API->>OEE: compute_machine_oee(machine, start, end)
    OEE->>CAL: planned_production_intervals(line, start, end)
    CAL->>CAL: pure computation over already-loaded rows
    CAL-->>OEE: planned intervals (shift time minus breaks and maintenance)
    OEE->>SI: machine_state_intervals(machine_id, start, end)
    SI->>DB: latest state event at or before start
    SI->>DB: state events strictly inside the window
    SI-->>OEE: clipped RUNNING/IDLE/DOWN intervals
    OEE->>DB: count events in the window (start, end]
    OEE->>OEE: Availability, Performance, Quality, OEE
    OEE-->>API: OeeResult
    API-->>C: 200 OK (JSON)
```

## Key design choices

- **Events are facts, results are views.** State/count events are
  append-only; every OEE/downtime/reliability number is computed at query
  time from them. There is no risk of a cached aggregate drifting from its
  inputs. See [ADR-0001](adr/0001-event-sourced-not-precomputed.md).
- **Planned time comes from an explicit calendar, not machine state.** A
  break or maintenance window reduces Planned Production Time regardless of
  what a machine happens to report during it; see
  [ADR-0002](adr/0002-explicit-planned-time-calendar.md).
- **A loss can be explained.** A line model is rebuilt from raw signals and
  replayed without each set of causes. See [explain/design.md](explain/design.md).
- **No worker inside the API.** An optional program copies signals from the
  gateway; see [ADR-0004](adr/0004-raw-signals-and-gateway-sync.md). Unlike the sibling
  `industrial-telemetry-gateway`, there is no continuous polling loop to
  isolate; see [ADR-0003](adr/0003-no-separate-worker-process.md).

## Failure handling

| Failure | Behaviour |
|---|---|
| Database down | `/health/ready` returns 503; ingestion and query endpoints return 500 and the client is expected to retry |
| Malformed event (e.g. DOWN without a reason code) | Rejected at the API with 422 before it reaches storage |
| Query period with no events at all | Zero-valued, well-formed `OeeResult` (not an error) -- "never ran" is a valid, reportable state |
| Duplicate machine/line name | 409 Conflict |

## Extensions

Webhook delivery for findings, a materialized daily-rollup table for very
long history windows, multi-tenant API keys per line, and direct ingestion
adapters for common PLC/SCADA event formats.
