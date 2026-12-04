# ADR-0001: Store raw events, compute OEE at query time (no precomputed rollups)

- Status: Accepted
- Date: 2026-12-01

## Context

OEE can be computed either by (a) storing raw state/count events and
deriving every ratio at query time, or (b) precomputing and storing
per-shift/per-day rollups as data arrives, to make reads cheap. Plants also
regularly need to re-derive history after a correction (a reason code logged
wrong, a late count report) or a calendar change (a shift pattern edited
retroactively).

## Decision

Store only the raw, append-only `StateEvent` and `CountEvent` rows (plus the
calendar/master data). Every OEE, downtime Pareto, MTBF/MTTR and finding
value is computed on demand from them by `services/oee.py`, `downtime.py`,
`mtbf_mttr.py` and `findings.py`.

## Consequences

- Positive: there is never a cached number to distrust or invalidate. A
  shift-pattern edit or a late-arriving event is correctly reflected in the
  very next query, with no reconciliation job.
- Positive: the entire calculation is unit-testable as pure functions over
  small, hand-constructed event sets (see `tests/test_oee_math.py`).
- Negative: a query over a very long window (e.g. a full year) does more work
  per request than reading a precomputed row. Acceptable at the scale this
  project targets (single-plant, tens of machines); a materialized
  daily-rollup table is a documented, additive extension (see
  [architecture.md](../architecture.md#extensions)) if that ever becomes a
  bottleneck -- it would be built *from* the same event stream, not replace
  it.
