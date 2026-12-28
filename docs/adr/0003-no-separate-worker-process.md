# ADR-0003: No separate worker process

- Status: Accepted, updated by [ADR-0004](0004-raw-signals-and-gateway-sync.md)
- Date: 2026-12-01

## Context

The sibling `industrial-telemetry-gateway` project splits into an `api`
process and a `worker` process, because the worker runs a continuous polling
loop against field devices that must not be disturbed by API load. This
project has no polling loop: it only receives events pushed to it over HTTP
and computes derived values at query time (see
[ADR-0001](0001-event-sourced-not-precomputed.md)).

The one quasi-periodic task is findings evaluation
(`POST /findings/evaluate`), which checks every enabled threshold rule
against its rolling window.

## Decision

Ship a single `api` process/container. Findings evaluation is exposed as an
ordinary, idempotent API endpoint rather than run by an internal scheduler
thread; an external scheduler (cron, a Kubernetes `CronJob`, or the plant's
existing job scheduler) calls it at whatever cadence is wanted.

## Consequences

- Positive: a simpler deployment (one image, one compose service besides the
  database) with no inter-process coordination to reason about.
- Positive: findings can be evaluated on-demand (e.g. right before a shift
  handover report) as well as on a schedule, without a code change.
- Negative: if nothing ever calls `/findings/evaluate`, findings simply never
  get created -- there is no built-in fallback timer. This is made explicit
  in [deployment.md](../deployment.md) and [docker.md](../docker.md) as a
  required operational step, not an optional one.
