# ADR-0002: Planned Production Time comes from an explicit calendar, not machine state

- Status: Accepted
- Date: 2026-12-01

## Context

Availability needs a denominator: Planned Production Time. One option is to
infer it from machine state alone (e.g. "planned time is whenever the
machine isn't explicitly reported as 'on a scheduled break'"). The
alternative is to model shifts and breaks/maintenance windows as their own
calendar, independent of what any machine reports.

Early in development the two were conflated: Run Time was computed as total
RUNNING time over the whole query window and then simply clamped to the
planned time, which silently hid real downtime whenever a machine happened
to keep "running" through a modeled break (see `tests/test_oee_math.py` and
the worked examples in [low-level-design.md](../low-level-design.md) for the
arithmetic this produces).

## Decision

Model `ShiftPattern` (recurring shift windows) and `PlannedWindow` (recurring
breaks or one-off maintenance) explicitly per line, in
`services/calendar.py`. Planned Production Time is the shift time minus the
planned windows, computed purely from the calendar. Run Time is then the
*overlap in seconds* between a machine's RUNNING intervals and the planned-
production intervals -- not a simple sum of RUNNING time, and not a clamp
after the fact.

## Consequences

- Positive: Availability correctly reflects real stoppages even when they
  happen to coincide with, or run up against, a scheduled break.
- Positive: a line with no shift pattern configured still works sensibly
  (the whole query window is planned), so the simplest possible demo/test
  setup does not require defining a calendar first.
- Negative: the overlap computation is `O(intervals x planned windows)`
  rather than a single sum; irrelevant at the interval counts this project
  targets (per-machine events over a day to a few months), and easy to index
  further if it ever matters.
