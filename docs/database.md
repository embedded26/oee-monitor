# Database Design

PostgreSQL in production (via `psycopg`), SQLite for local development and
the test suite -- the same SQLAlchemy 2.0 models and Alembic migrations run
against both. Every table except `alembic_version` is created by
`migrations/versions/0001_initial.py`, except `signal_samples` and
`line_conditions`, which `0003_signals.py` adds.

## Entity-relationship diagram

```mermaid
erDiagram
    LINE ||--o{ MACHINE : has
    LINE ||--o{ SHIFT_PATTERN : schedules
    LINE ||--o{ PLANNED_WINDOW : excludes
    LINE ||--o{ LINE_CONDITION : "depends on"
    LINE ||--o{ SIGNAL_SAMPLE : records
    MACHINE ||--o{ STATE_EVENT : reports
    MACHINE ||--o{ COUNT_EVENT : reports
    MACHINE ||--o{ THRESHOLD_RULE : monitored_by
    MACHINE ||--o{ FINDING : raises
    PRODUCT ||--o{ COUNT_EVENT : "run on"
    THRESHOLD_RULE ||--o{ FINDING : evaluates_to

    LINE {
        int id PK
        string name UK
        string description
        string timezone
        datetime samples_since
    }
    MACHINE {
        int id PK
        int line_id FK
        string name
        float ideal_cycle_time_s
        bool enabled
        int position
        int buffer_after
        float travel_s
        datetime projected_until
    }
    LINE_CONDITION {
        int id PK
        int line_id FK
        string signal
        float low
        float high
        json affects
        json fault_codes
    }
    SIGNAL_SAMPLE {
        int id PK
        int line_id FK
        string signal
        datetime ts
        float value
    }
    PRODUCT {
        int id PK
        string code UK
        string name
        float ideal_cycle_time_s
    }
    STATE_EVENT {
        int id PK
        int machine_id FK
        datetime ts
        string state
        string reason_code
        string note
    }
    COUNT_EVENT {
        int id PK
        int machine_id FK
        int product_id FK
        datetime ts
        int good_count
        int reject_count
    }
    SHIFT_PATTERN {
        int id PK
        int line_id FK
        string name
        string weekdays
        time start_time
        time end_time
        bool enabled
    }
    PLANNED_WINDOW {
        int id PK
        int line_id FK
        string kind
        string label
        string recurrence
        string weekdays
        time start_time
        time end_time
        datetime start_at
        datetime end_at
    }
    THRESHOLD_RULE {
        int id PK
        int machine_id FK
        string metric
        float threshold
        float window_hours
        bool enabled
    }
    FINDING {
        int id PK
        int machine_id FK
        int rule_id FK
        string metric
        float threshold
        float actual_value
        datetime window_start
        datetime window_end
        string status
    }
```

## Tables

| Table | Purpose | Notable constraints |
|---|---|---|
| `lines` | A production line grouping machines | `name` unique |
| `machines` | A single piece of equipment with a default ideal cycle time | `(line_id, name)` unique |
| `products` | Per-product ideal cycle time override | `code` unique |
| `state_events` | Machine state changes, reported or derived from signals | `reason_code` required (enforced at the API) when `state = 'DOWN'` |
| `count_events` | Part-count reports, reported or derived from signals | at least one of good/reject > 0 (enforced at the API) |
| `shift_patterns` | Recurring shift definitions per line | `weekdays` is a CSV of `0`(Mon)-`6`(Sun) |
| `planned_windows` | Recurring breaks or one-off maintenance windows | `recurrence='daily'` requires `start_time`/`end_time`; `='once'` requires `start_at`/`end_at` |
| `threshold_rules` | Rolling-window alerting rules | |
| `findings` | Alert history (open/resolved) | |
| `signal_samples` | Raw PLC readings, the evidence of explanations | `(line_id, signal, ts)` unique, so sending twice is harmless |
| `line_conditions` | Shared conditions such as air pressure, with limits | `(line_id, signal)` unique |

## Indexes

- `ix_state_events_machine_ts` on `(machine_id, ts)` -- every OEE/Pareto/MTBF
  query scans a machine's events ordered by time; this is the hot path.
- `ix_count_events_machine_ts` on `(machine_id, ts)` -- same reasoning for
  part counts.
- `ix_findings_machine_status` on `(machine_id, status)` -- listing a
  machine's open findings is the common dashboard query.

## Why events are never updated

`StateEvent` and `CountEvent` rows are treated as a ledger. Every analytical result (OEE, Pareto,
MTBF/MTTR, findings) is derived from them at query time rather than stored, so there is no risk of
a cached number drifting from the facts that produced it, and a correction is simply a new event
(mirroring how a real SCADA historian is used). See
[ADR-0001](adr/0001-event-sourced-not-precomputed.md).

Events with `derived = true` are different: they are computed from `signal_samples`, which is the
ledger in that case. If a signal arrives late, the derived events from that minute on are replaced.

## Retention

`signal_samples` grows by far the fastest: about 6,000 rows per hour for a line of four machines. With
`SIGNAL_RETENTION_DAYS` the sync deletes old ones every hour. Without the sync, run
`python -m oee_monitor.purge` from a scheduler. The last value of each signal stays. Explanations of
the deleted time are no longer possible, while the reports still are, because state and count events
were derived from the samples. `lines.samples_since` records how far this went, and signals from
before it are no longer accepted.

No retention job for events ships in this project (out of scope --
see [requirements.md](requirements.md)); for a long-lived deployment, cold
event data older than a chosen horizon (e.g. 2 years) can be exported and
pruned, since nothing else in the system depends on events beyond the
retention window other than historical OEE queries over that window.
