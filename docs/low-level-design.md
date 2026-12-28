# Low-Level Design

## Module map

```
services/
  calendar.py          Shift patterns + planned windows -> planned-production intervals
  state_intervals.py   StateEvent rows -> concrete, clipped [start,end) state intervals
  oee.py               Availability / Performance / Quality / OEE, per machine and per line
  downtime.py           Pareto breakdown of DOWN intervals by reason code
  mtbf_mttr.py         MTBF / MTTR from DOWN intervals tagged as failures
  findings.py          Rolling-window threshold rule evaluation -> Finding rows
  simulator.py         Full-day demo data generator + human-readable report
```

All five analytical services (`oee`, `downtime`, `mtbf_mttr`, `findings`, and
the calendar/state-interval helpers they share) are pure functions of the
database contents over an explicit `[start, end)` window: given the same
rows, they always return the same result. Nothing is cached or
pre-aggregated.

## The OEE formulas

OEE follows the standard SEMI E10 / TPM definitions.

### Planned Production Time (PPT)

The time during which the line is scheduled to produce, independent of what
any machine actually did. It is the union of the line's `ShiftPattern`
occurrences inside the query window, minus the union of its `PlannedWindow`
occurrences (recurring breaks, one-off maintenance) inside the same window.
If a line has no shift pattern configured at all, the entire query window is
treated as planned (continuous operation), still reduced by any planned
windows. See `services/calendar.py`.

### Run Time

The portion of Planned Production Time during which the machine's reported
state was `RUNNING`. Concretely: the overlap, in seconds, between the
machine's RUNNING intervals (from `services/state_intervals.py`) and the
line's planned-production intervals. Time a machine spends RUNNING *outside*
a planned window (for example, unplanned overtime during a scheduled break)
is real production but is not counted as Run Time for the Availability
ratio, because Availability is always measured against Planned Production
Time.

The API cuts a query period off at the current time before calling the
services, so a machine's last state is never extended into the future
(`api/period.py`).

### Down Time

`Down Time = Planned Production Time - Run Time`. This bundles both reported
`DOWN` time and reported `IDLE` time that falls inside planned production --
both represent planned capacity that was not used to run. The downtime
*Pareto* breakdown (below) narrows specifically to `DOWN` intervals, which
carry a reason code; `IDLE` time is typically short, unattributed micro-stops.

### The three ratios

```
Availability = Run Time / Planned Production Time

Performance  = (Ideal Cycle Time x Total Count) / Run Time

Quality      = Good Count / Total Count

OEE          = Availability x Performance x Quality
```

- **Total Count** = Good Count + Reject Count, summed from `CountEvent` rows
  whose timestamp falls in `(start, end]` (a count event's timestamp marks
  the *end* of the accumulation window it reports -- "500 good parts since
  the last report, as of 14:00" -- so it belongs to the period it closes).
  Only parts made in planned time count, to match Run Time; otherwise
  overtime parts would inflate Performance. A report covers the time since
  the previous one. If the machine ran both inside and outside planned time
  in that window, its parts are split by running time: 1000 parts reported
  at 10:30 for a run since 08:00, with the shift ending at 10:00, give
  `1000 x 2 h / 2.5 h = 800` planned parts. The rest is `unplanned_count`.
  This assumes an even production rate while RUNNING. Report `IDLE` when a
  machine stands still in a break, and report counts at shift changes when
  exact figures matter.
- **Ideal Cycle Time** is the machine's configured `ideal_cycle_time_s`
  unless count events in the period reference a `Product` with its own ideal
  cycle time, in which case a count-weighted average across the products
  actually run is used, so Performance stays correct on a line that changes
  products mid-period.
- **Performance is capped at 1.0.** A ratio above 100% is not physically
  meaningful for a correctly configured line (it would mean the machine
  exceeded its own rated ideal rate); when it happens in practice it
  indicates the ideal cycle time is configured too conservatively, which is
  a data-quality signal, not a real efficiency gain.
- When `Planned Production Time` is zero (no shift scheduled) or `Run Time`
  is zero (never ran) or `Total Count` is zero (nothing counted yet), the
  corresponding ratio is `0.0` rather than raising -- these are valid,
  reportable states, not error conditions.

### Worked example 1 -- continuous run, no shift configured

A machine with no shift pattern runs continuously (`RUNNING`) for a queried
2-hour window and reports 600 parts (570 good, 30 reject) at the end,
`ideal_cycle_time_s = 10`:

```
Planned Production Time = 7200 s (whole window, no shift/breaks configured)
Run Time                = 7200 s (RUNNING the entire window)
Availability            = 7200 / 7200               = 1.0
Performance             = (10 * 600) / 7200          = 0.8333...
Quality                 = 570 / 600                  = 0.95
OEE                     = 1.0 * 0.8333... * 0.95      = 0.7917
```

See `tests/test_oee_math.py::test_oee_continuous_run_no_shift_no_downtime`
for the executable version of this example.

### Worked example 2 -- one breakdown in an 8-hour window

Same idea, but the 8-hour queried window (used directly as the planned
window -- no shift pattern needed when the query itself *is* the shift) has
a 1-hour `DOWN`/`breakdown` interval in the middle, `ideal_cycle_time_s = 5`,
and 4536 parts reported (4300 good, 236 reject):

```
Planned Production Time = 28800 s
Run Time                = 4h + 3h = 25200 s
Down Time               = 28800 - 25200 = 3600 s (matches the 1h breakdown)
Availability            = 25200 / 28800              = 0.875
Performance             = (5 * 4536) / 25200          = 0.9
Quality                 = 4300 / 4536                 = 0.9480
OEE                     = 0.875 * 0.9 * 0.9480         = 0.7466
```

See `tests/test_oee_math.py::test_oee_with_a_breakdown_interval`.

### Worked example 3 -- line rollup

Two machines on one line run the full 1-hour queried window with no
downtime. `m1` (ideal 2 s) reports 1800 parts (1700 good); `m2` (ideal 4 s)
reports 900 parts (800 good). The line rollup sums the numerators and
denominators rather than averaging the machines' ratios, which keeps
`OEE = Availability * Performance * Quality` true at the line level too:

```
run_time (pooled)   = 3600 + 3600               = 7200 s
planned_time(pooled) = 3600 + 3600               = 7200 s  -> Availability = 1.0
total_count          = 1800 + 900                = 2700
weighted ideal cycle = (2*1800 + 4*900) / 2700    = 2.6667 s
Performance          = (2.6667 * 2700) / 7200      = 1.0
Quality              = (1700 + 800) / 2700         = 0.9259
OEE                  = 1.0 * 1.0 * 0.9259          = 0.9259
```

See `tests/test_oee_math.py::test_line_rollup_equals_weighted_aggregate_of_machines`.

## Downtime Pareto

For a period, every `DOWN` state interval is grouped by `reason_code` (a
missing code is grouped as `"unspecified"`, which should not occur in
practice since the API requires one). For each reason: total seconds,
occurrence count, and share of total downtime. Reasons are sorted by total
seconds descending, optionally truncated to the top N. Shares always sum to
1.0 across the full (non-truncated) result.

## MTBF / MTTR

Computed from `DOWN` intervals whose `reason_code` is in a configurable set
(`("breakdown",)` by default -- changeovers, material shortages and planned
maintenance are scheduled/logistics events, not equipment failures, so they
are excluded unless a caller explicitly widens the set):

```
MTBF = total RUNNING time in the period / number of failures
MTTR = total downtime from those failures / number of failures
```

Both are `None` (not `0.0`) when there were zero failures in the period,
since a rate per failure is undefined without at least one failure -- a bare
`0.0` would misleadingly read as "fails every zero seconds". See
`tests/test_mtbf_mttr.py`.

## Findings (threshold alerting)

A `ThresholdRule` names a machine, a metric (`oee` | `availability` |
`performance` | `quality`), a threshold (0-1) and a rolling `window_hours`.
Evaluating a rule (`services/findings.py::evaluate_rule`) computes that
metric over `(now - window_hours, now]` using the same `compute_machine_oee`
used everywhere else, so a finding's threshold is checked with *exactly* the
same arithmetic a dashboard would show. If the value is below threshold and
no finding is already open for that rule, a new `Finding` is created; if one
is already open its `actual_value`/`window_end` are refreshed. If the value
has recovered above threshold, any open finding for that rule is marked
`resolved`. `POST /findings/evaluate` runs every enabled rule once; a
scheduler can call it as often as desired (there is no internal timer).
