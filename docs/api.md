# API Reference

Base URL: `http://localhost:8004` (default; see `.env` → `API_PORT`).
Every endpoint except `/health/*` and the empty page `/explain` requires the header `X-API-Key: <key>`.
Interactive docs: `GET /docs` (Swagger UI), `GET /redoc`.

All timestamps are ISO 8601. Any offset is accepted and converted to UTC, which is also
how responses are returned. Shift times, break times and the `day` of a report are local to the
line, in its `timezone` (default UTC). All ratios
(Availability, Performance, Quality, OEE) are floats in `[0.0, 1.0]`.

## Health

| Method | Path | Description |
|---|---|---|
| GET | `/health/live` | Liveness probe; always 200 if the process is up |
| GET | `/health/ready` | Readiness probe; 503 if the database is unreachable |
| GET | `/metrics` | Request counts, durations and process figures in the Prometheus format; needs the API key |

## Lines and machines

| Method | Path | Description |
|---|---|---|
| POST | `/lines` | Create a line (`name`, `description`, `timezone`: an IANA name such as `Asia/Kolkata`) |
| GET | `/lines` | List lines |
| GET | `/lines/{line_id}` | Get a line |
| PATCH | `/lines/{line_id}` | Update `description` and/or `timezone` |
| DELETE | `/lines/{line_id}` | Delete a line (cascades to its machines, events, calendar) |
| POST | `/lines/{line_id}/machines` | Create a machine (`name`, `ideal_cycle_time_s`, `enabled`, and for explanations `position`, `buffer_after`, `travel_s`) |
| GET | `/lines/{line_id}/machines` | List a line's machines |
| GET | `/lines/machines/{machine_id}` | Get a machine |
| PATCH | `/lines/machines/{machine_id}` | Update `ideal_cycle_time_s` and/or `enabled` |
| DELETE | `/lines/machines/{machine_id}` | Delete a machine |

## Products

| Method | Path | Description |
|---|---|---|
| POST | `/products` | Create a product (`code`, `name`, `ideal_cycle_time_s`) |
| GET | `/products` | List products |
| GET | `/products/{product_id}` | Get a product |

## Ingestion

| Method | Path | Description |
|---|---|---|
| POST | `/machines/{machine_id}/state-events` | Report a state change: `state` (`RUNNING`\|`IDLE`\|`DOWN`), `reason_code` (required iff `state="DOWN"`, one of `changeover`, `breakdown`, `no_material`, `planned_maintenance`, `operator_break`, `other`), optional `note`, optional `ts` (defaults to now) |
| POST | `/machines/{machine_id}/count-events` | Report part counts since the last report: `good_count`, `reject_count` (at least one > 0), optional `product_id`, optional `ts` |

Example:

```bash
curl -s -H "X-API-Key: $API_KEY" -X POST "$API_URL/machines/1/state-events" \
  -H "Content-Type: application/json" \
  -d '{"state": "DOWN", "reason_code": "breakdown", "note": "hydraulic leak"}'

curl -s -H "X-API-Key: $API_KEY" -X POST "$API_URL/machines/1/count-events" \
  -H "Content-Type: application/json" \
  -d '{"good_count": 480, "reject_count": 12}'
```

## Shift calendar

| Method | Path | Description |
|---|---|---|
| POST | `/lines/{line_id}/shift-patterns` | Create a recurring shift: `name`, `weekdays` (CSV, `0`=Mon..`6`=Sun), `start_time`, `end_time` (may cross midnight) |
| GET | `/lines/{line_id}/shift-patterns` | List a line's shift patterns |
| DELETE | `/lines/shift-patterns/{pattern_id}` | Delete a shift pattern |
| POST | `/lines/{line_id}/planned-windows` | Create a break/maintenance window: `kind` (`break`\|`maintenance`), `label`, `recurrence` (`daily`\|`once`) + the matching fields (`weekdays`/`start_time`/`end_time` for daily, `start_at`/`end_at` for once) |
| GET | `/lines/{line_id}/planned-windows` | List a line's planned windows |
| DELETE | `/lines/planned-windows/{window_id}` | Delete a planned window |

## OEE

| Method | Path | Description |
|---|---|---|
| GET | `/oee/machines/{machine_id}` | OEE for one machine. Query params: either `day=YYYY-MM-DD`, or both `start` and `end` (ISO 8601) |
| GET | `/oee/lines/{line_id}` | OEE rolled up across every enabled machine on a line, same query params |

A period is cut off at the current time, because the last reported state would otherwise
be extended into hours that have not happened. `period_end` in the response is the end that
was used. The same applies to the downtime and reliability endpoints.

Response (`OeeResult`):

```json
{
  "scope": "machine", "scope_id": 1,
  "period_start": "2026-11-02T00:00:00Z", "period_end": "2026-11-03T00:00:00Z",
  "planned_time_s": 81000.0, "run_time_s": 77112.0, "down_time_s": 3888.0,
  "unconfirmed_run_time_s": 0.0,
  "good_count": 17951, "reject_count": 335, "total_count": 18286, "unplanned_count": 0,
  "ideal_cycle_time_s": 4.0,
  "availability": 0.952, "performance": 0.949, "quality": 0.982, "oee": 0.886
}
```

The counts cover parts made in planned time. `unplanned_count` is the number of parts made
outside it, such as in overtime; they do not affect the ratios.

A state lasts until the next one is reported. If a machine falls silent while `RUNNING`, its run time
goes on without parts: `oee` stays right, but the loss appears in `performance` and not in
`availability`. `unconfirmed_run_time_s` is the run time after the last report of the machine. If it is
longer than your reporting interval, check the connection before you act on the split.

## Downtime and reliability

| Method | Path | Description |
|---|---|---|
| GET | `/downtime/machines/{machine_id}/pareto` | Downtime Pareto for a machine. Required `start`, `end`; optional `top_n` |
| GET | `/reliability/machines/{machine_id}/mtbf-mttr` | MTBF/MTTR for a machine. Required `start`, `end`; optional `failure_reasons` (CSV, defaults to `breakdown`) |

## Signals and explanations

See [explain/README.md](explain/README.md) for how to use these and read the result.

| Method | Path | Description |
|---|---|---|
| POST | `/lines/{line_id}/conditions` | Name a signal that several machines depend on: `signal`, `low` and/or `high`, `affects`, optional `fault_codes` |
| GET | `/lines/{line_id}/conditions` | List the conditions of a line |
| POST | `/lines/{line_id}/samples` | Store up to 10,000 raw samples: `signal`, `ts`, `value`. Known samples are skipped. Send them oldest first: later ones for an earlier time do not reach the state and count events |
| GET | `/lines/{line_id}/samples.csv` | The samples behind an explanation of the same period |
| GET | `/lines/{line_id}/explanation` | What the line lost and why |
| GET | `/lines/{line_id}/explanation/certificate` | The same with its evidence, for `oee_monitor.explain.verify` |
| GET | `/lines/{line_id}/explanation/trace` | Why a `machine` was not producing at a moment (`at`), followed to the origin |
| GET | `/explain` | Page that replays a shift. It holds no data and asks for the API key |

All `GET` endpoints for a period need `start` and `end`, at most 24 hours apart. `409` means that the
line cannot be explained: no machine has a `position`, or no signals are stored for the period.

## Threshold rules and findings

| Method | Path | Description |
|---|---|---|
| POST | `/threshold-rules` | Create a rule: `machine_id`, `metric` (`oee`\|`availability`\|`performance`\|`quality`), `threshold` (0-1), `window_hours` |
| GET | `/threshold-rules` | List rules, optionally filtered by `machine_id` |
| DELETE | `/threshold-rules/{rule_id}` | Delete a rule |
| POST | `/findings/evaluate` | Evaluate every enabled rule now; creates/refreshes/resolves findings |
| GET | `/findings` | List findings, optionally filtered by `machine_id` and `status` (`open`\|`resolved`) |

## Errors

Standard HTTP status codes: `401` (missing/invalid API key), `404` (unknown
id), `409` (duplicate name/code), `422` (validation error -- includes a
pydantic-style field error list), `500` (unhandled server error, logged with
a request id returned in the `X-Request-ID` response header).
