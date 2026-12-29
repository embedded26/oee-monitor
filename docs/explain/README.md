# Why did the line lose OEE?

`GET /lines/{id}/explanation` splits the lost output of a line between its causes, in parts. The
shares add up to the whole loss. Each number can be followed back to the PLC readings it rests on, and
a separate program can check the result. `/explain` shows the same as a page with a replay of the shift.

![The replay page](../images/explain.png)

Everything here has been tested on simulated lines only. How well it works, and where it fails, is in
[results.md](results.md). How it works is in [design.md](design.md).

## Try it

```bash
./entry.sh demo       # a shift with five faults, explained, next to what the simulator knows
./entry.sh factory    # a line that runs live behind the telemetry gateway
```

`demo` records eight hours of a simulated filling line in which the filler stops loudly, low air
pressure slows two machines, the labeller stops at the same time, the capper rejects parts and the
gateway is offline for ten minutes. It then prints what was found beside what was injected.

`factory` starts the whole chain in real time: a simulated line that answers over Modbus TCP, the
[industrial telemetry gateway](https://github.com/embedded26/industrial-telemetry-gateway) that polls
it, and the sync that brings the signals here. The faults repeat every 15 minutes.

## What it needs

**Signals.** Per machine `state` ([PackML](https://www.omac.org/packml) state number), `fault_code`,
`good_total`, `reject_total` and `heartbeat`, named `<machine>.<signal>`. Counters may wrap at 16 or
32 bits or restart. The heartbeat has to change every few seconds, because a machine that is silent for
15 seconds counts as not observed.

**The line.** For each machine its `position` in the flow, `ideal_cycle_time_s`, `buffer_after` (places
for parts before the next machine) and `travel_s` (how long a part takes to get there).

**Shared conditions, if there are any.** For example compressed air: the signal, its limits, and which
machines depend on it. If those machines slow down while the signal is outside its limits, the
condition is named as one cause.

```bash
curl -H "X-API-Key: $API_KEY" -H "Content-Type: application/json" \
  -X POST "$API_URL/lines/1/conditions" \
  -d '{"signal": "air_pressure", "low": 5.0, "affects": ["filler", "capper"]}'
```

Send samples oldest first. Older ones that arrive later still change the explanation, but the state and
count events behind `/oee` are derived only once and miss them.

Signals arrive in one of two ways: post them to `/lines/{id}/samples`, or let
`python -m oee_monitor.gateway_sync` copy them from the telemetry gateway. A gateway device is matched
by its name: `<line>.<machine>`, or just `<machine>` if only one line has a machine of that name.

## How to read the result

| Kind | Meaning |
|---|---|
| `stop` | The machine stopped, grouped by fault code |
| `slow` | It ran slower than it usually does |
| `pace` | It never reached its ideal cycle time. Often the setting is wrong |
| `scrap` | It rejected more parts than usual |
| `supply`, `outfeed` | Nothing came to the first machine, or nothing could leave the last one |
| `false_wait` | It waited although parts and room were there. Often a sensor |
| `condition` | A shared condition was outside its limits and slowed down the machines that need it |
| `unobserved` | Parts are missing from a time without data. The reason is not known, and that is said |
| `background` | Small losses everywhere |

- `parts` is the share of the loss. `alone` is what would have been gained if only this cause had not
  happened. If two causes hide each other, `alone` is small for both and `masked_by` names the partner.
- `structural` is what an undisturbed line would not have reached either, for example because buffers
  had to fill first. It is negative if the line could draw on stock.
- `model_error` is the difference between the line model and the counted output. Above 3 % the result is
  marked `low_confidence`.
- If a counter restarted, OEE is a range from `oee` to `oee_high`.

**This OEE is not the one from `/oee/lines/{id}`.** Here it is the good output of the last machine
against the pace of the slowest one, because that is what the line delivers. The rollup adds up machine
times, so a machine that waits counts against it.

## Check a result yourself

```bash
Q="start=2026-12-28T06:00:00Z&end=2026-12-28T14:00:00Z"
curl -H "X-API-Key: $API_KEY" "$API_URL/lines/1/explanation/certificate?$Q" > certificate.json
curl -H "X-API-Key: $API_KEY" "$API_URL/lines/1/samples.csv?$Q" > samples.csv
PYTHONPATH=src python -m oee_monitor.explain.verify certificate.json samples.csv
```

The verifier uses only the standard library and imports nothing from the engine. It works out good parts
and OEE from the cited counter readings, checks the sums and the confidence, checks that each stop is
shown by a reading, and compares the evidence with the recorded samples. If one sample was changed, added
or removed, it fails.

With up to 10 causes it also computes every share again from the table of outcomes. With more causes that
table would be too large and is left out, so only the sum of the shares is checked. The verifier never
checks that the line model is right, or how a slow or scrap episode was measured. It prints what it did
not check.

## Limits

- One serial line: no parallel machines, rework or product mix.
- A period of at most 24 hours. Up to 10 causes the split is exact, above that it is sampled and
  `std_error` says how far off it may be.
- Two causes that always occur together cannot be told apart.
