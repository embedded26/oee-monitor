# Operations Runbook

## Health

```bash
./entry.sh ps        # container status
./entry.sh health    # /health/live and /health/ready
./entry.sh logs api
```

| Signal | Healthy value |
|---|---|
| `/health/ready` | 200 `{"status":"ok","database":"up"}` |
| `GET /lines/{id}/machines` | machines listed, `enabled: true` for active equipment |
| `GET /findings?status=open` | empty, or only findings the shift is already aware of |

Logs are JSON, one object per line, so they can be filtered with `jq`:

```bash
docker compose logs api --no-log-prefix | jq 'select(.status >= 500)'
```

## Metrics

`/metrics` counts requests by route and status, and measures how long they take. A crash counts as
status 500. It needs the API key, so tell Prometheus to send it:

```yaml
scrape_configs:
  - job_name: oee-monitor
    http_headers:
      X-API-Key: { files: [/etc/prometheus/oee-monitor.key] }
    static_configs:
      - targets: ["oee-monitor:8004"]
```

Two alerts to start with:

```yaml
- alert: ServerErrors
  expr: sum(rate(http_requests_total{job="oee-monitor",status=~"5.."}[5m])) > 0
  for: 5m
- alert: ServiceDown
  expr: up{job="oee-monitor"} == 0
  for: 2m
```

The figures describe one API process and start at zero when it restarts.

## Troubleshooting

| Symptom | Likely cause | Action |
|---|---|---|
| `Availability` always looks like 100% even with known stoppages | No shift pattern configured, so the whole queried period counts as planned and short IDLE/DOWN gaps may fall outside it, or state events are missing | `GET /lines/{id}/shift-patterns`; confirm `POST .../state-events` calls are actually arriving (check the event's own `GET` response) |
| `Performance` is always exactly 100% | `ideal_cycle_time_s` configured too low (too lenient) for the machine or product | Compare against the real rated cycle time; it is capped at 100%, which can mask an under-configured value -- see [low-level-design.md](low-level-design.md) |
| `Quality` seems too low/high | Reject counts logged against the wrong machine, or a product's `ideal_cycle_time_s`/count split is wrong | Check `/machines/{id}/count-events` payloads at the source |
| Downtime Pareto total doesn't match what the floor reports | A `DOWN` interval's reason code was recorded incorrectly, or it was never closed (no following state event) | Review `state_events` ordering for the machine; the last event in a period always extends to the query's `end`, so a forgotten "back to RUNNING" event inflates downtime |
| MTBF/MTTR return `null` | Zero `breakdown`-reason `DOWN` intervals in the period | Expected when there have been no breakdowns; widen `failure_reasons` only if the convention should include other reason codes |
| A `Finding` never resolves | The rolling window still includes the original breach, or the rule hasn't been re-evaluated | `POST /findings/evaluate`; check the finding's `window_start`/`window_end` versus `window_hours` |
| `/health/ready` returns 503 | Database down or credentials wrong | `./entry.sh logs db`; check `.env` |
| 401 on every call | Wrong key | Use `API_KEY` from `.env` in the `X-API-Key` header |
| Shifts are off by some hours | The line has no `timezone`, so its shift times are read as UTC | `PATCH /lines/{id}` |
| 409 on `POST /lines` or `/lines/{id}/machines` | Name already exists | `GET` the existing resource and reuse its id, or pick a new name |

## Common procedures

**Set the time zone of a plant:** `PATCH /lines/{id}` with `{"timezone": "Asia/Kolkata"}`. Shift and
break times are then read as local times, also for periods in the past, because nothing is stored.

**Add a machine:** `POST /lines/{line_id}/machines`. It can report events
immediately; no restart needed.

**Add/adjust the shift calendar:** `POST /lines/{line_id}/shift-patterns` and
`/planned-windows`. Takes effect on the next OEE query (nothing is cached).

**Temporarily disable a machine from reporting/rollups:** `PATCH
/lines/machines/{machine_id}` with `{"enabled": false}`; it is excluded from
line rollups (`compute_line_oee` only includes enabled machines).

**Rotate the API key:** update `API_KEY` in `.env`, run `./entry.sh restart`,
update clients.

**Re-check all alert thresholds now:** `POST /findings/evaluate`.

**Full reset (demo only):** `./entry.sh clean` removes containers *and*
volumes.
