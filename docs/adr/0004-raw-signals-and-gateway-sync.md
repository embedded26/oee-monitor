# ADR-0004: Store raw signals and copy them from the gateway

- Status: Accepted
- Date: 2026-12-29
- Updates: [ADR-0003](0003-no-separate-worker-process.md)

## Context

State and count events are enough to compute OEE, but not to explain it. They no longer say when a
counter was read, whether a machine was silent, or what the air pressure was. The telemetry gateway
already stores all of that, with its time stamps.

ADR-0003 states that this service has no polling loop.

## Decision

- Raw samples are stored in `signal_samples`, one row for each signal and time. Explanations read only
  these. State and count events are derived from them, so the existing reports work with the same data.
- An optional program, `oee_monitor.gateway_sync`, reads the history of the gateway through its REST API
  and stores what is new. It continues from the newest sample in the database and keeps no position of
  its own.
- The API still has no background work. Without a gateway nothing changes, and samples can also be
  posted.

## Alternatives

- **Subscribe to MQTT.** Faster, but a message that is missed is gone. The history can be read again
  after an outage, and a delay of a few seconds does not matter here.
- **Let the gateway push events.** Then every producer would have to know how this service sees a
  machine, and the raw evidence would be lost.

## Consequences

- Positive: an explanation can cite the readings it rests on, and late samples correct it.
- Positive: the sync can be stopped, restarted or run twice at the same time without doubling anything.
  Writers of one line take turns, so several API replicas are safe as well.
- Negative: raw samples need far more space than events. A line of four machines stores about 6,000 rows
  per hour. There is no retention job yet.
- Negative: the sync reads again only the last 30 seconds before the newest sample of each signal. A
  value that the gateway stored later than that would be missed. The present gateway stores a value right
  after reading it and drops it if that fails, so this does not happen today. It would with a gateway that
  buffers.
- Negative: events are derived once. Samples that arrive for a time before the last derived one change
  the explanation but not the events.
