# How well does it work?

Measured on 2026-12-29 on simulated shifts, never on a real line. The shifts use random seeds that were
not used while the engine was written, and the engine was not changed after they were run.

280 different shifts were run under seven conditions, 1,400 runs in total. In 1,078 of them something
cost at least 1 % of the output, and the largest cause was named correctly in 1,072. In one run a harmless
cause was blamed for a relevant loss.

## Setup

- A shift is four hours on a random line of three to six machines, with faults from one of 14
  situations, among them three without any loss to find.
- The plant (`oee_monitor.plant`) moves single parts and shares no code with the engine. The **true loss**
  of each fault is its Shapley value over runs of the plant with and without the faults, all with the
  same random numbers.
- A main cause counts as **found** if the largest cause named is the one that cost the most, or one
  within 10 % of it.
- **Wrongly blamed** means that at least 2 % of the ideal output is put down to something that cost next
  to nothing.
- **Size error** is the mean error of the loss per cause, in points of OEE.

Three methods see the same samples. *Chart* is the usual ranking of reported stops by duration. *Single*
is this engine with each cause removed on its own. *Split* is what the service uses.

## Results

| Conditions | Shifts | Found: split | single | chart | Wrongly blamed: split | Size error: split | single | chart | Worst model error | Low confidence |
|---|--:|--:|--:|--:|--:|--:|--:|--:|--:|--:|
| As configured, polled every second | 280 | 215/215 | 214/215 | 59/215 | 0 | 0.13 | 0.42 | 4.17 | 0.41 % | 0 |
| Polled every 2.5 s, 5 % of polls lost | 280 | 214/215 | 213/215 | 59/215 | 1 | 0.15 | 0.44 | 4.17 | 1.53 % | 0 |
| Configured cycle times off by up to 5 % | 140 | 108/108 | 107/108 | 30/108 | 0 | 0.32 | 0.50 | 4.19 | 3.05 % | 2 |
| Configured buffer sizes off by up to 20 % | 140 | 108/108 | 107/108 | 30/108 | 0 | 0.15 | 0.40 | 4.17 | 0.39 % | 0 |
| Conveyors of 5 to 30 s, known to within 30 % | 140 | 106/108 | 106/108 | 30/108 | 0 | 0.20 | 0.48 | 4.18 | 6.17 % | 1 |
| 2 to 8 short jams per hour on every machine | 140 | 107/108 | 107/108 | 29/108 | 0 | 0.19 | 0.44 | 4.12 | 0.64 % | 0 |
| All of these at once | 280 | 214/216 | 215/216 | 60/216 | 0 | 0.32 | 0.58 | 4.18 | 3.21 % | 9 |

By situation, for the first row:

| Situation | Found: split | chart | Size error: split | single | chart |
|---|--:|--:|--:|--:|--:|
| single stop | 18/18 | 18/18 | 0.08 | 0.07 | 1.38 |
| micro-stops | 19/19 | 19/19 | 0.22 | 0.06 | 1.59 |
| slow running | 20/20 | 0/20 | 0.25 | 0.10 | 8.41 |
| scrap | 18/18 | 0/18 | 0.19 | 0.07 | 3.45 |
| supply or outfeed | 20/20 | 0/20 | 0.14 | 0.07 | 7.99 |
| false waiting | 20/20 | 0/20 | 0.12 | 0.05 | 6.16 |
| shared condition | 20/20 | 0/20 | 0.18 | 0.08 | 9.10 |
| overlapping stops | 20/20 | 19/20 | 0.14 | 4.40 | 5.43 |
| loud and quiet | 20/20 | 0/20 | 0.16 | 0.09 | 4.51 |
| three faults | 20/20 | 3/20 | 0.17 | 0.74 | 4.05 |
| loss while blind | 20/20 | 0/20 | 0.23 | 0.11 | 6.29 |
| blind but fine | - | - | 0.00 | 0.00 | 0.00 |
| harmless excursion | - | - | 0.00 | 0.00 | 0.00 |
| no fault | - | - | 0.00 | 0.01 | 0.00 |
| all | 215/215 | 59/215 | 0.13 | 0.42 | 4.17 |

## What this says, and what it does not

- **The chart finds stops and nothing else.** Slow running, scrap, missing material and data gaps are not
  stops, so most of its misses are by design. For single stops it names the cause as well as the engine
  does, but it does not know what a buffer absorbed.
- **The Shapley split is not needed to find the main cause.** Removing one cause at a time finds it as
  often. The split matters for the size of a loss when stops overlap: an error of 0.1 instead of 4.4
  points of OEE. In simple cases it is slightly less exact.
- **The conditions were chosen by the author of the engine.** A real line will have faults that are not
  in this list.
- The jams in two of the conditions are left out of the comparison, because their true loss is not
  measured. Where configured cycle times are wrong, a `pace` finding is left out too, because it is right
  to question the setting.

## Known failures

| Shift | True cause | Answer | Why |
|---|---|---|---|
| slow running 10019, polled slowly | `m2` slow | `m3` slow | With readings up to 2.5 s late, the buffer of five places between them does not show which one sets the pace |
| slow running 10002, conveyors | `m4` slow, 83 parts | nothing named | The loss is shown as model error, 2.8 % of the ideal output, just below the limit for low confidence |
| loss while blind 10005, conveyors | 213 parts lost without data | nothing named | Shown as model error, and marked low confidence |
| loud and quiet 10000, jams | `m1` 256, `m4` 224 | `m4` 248, `m1` 242 | Both found, in the wrong order |
| loud and quiet 10000, all at once | `m1` 254, `m4` 228 | `m4` 263, `m1` 254 | Both found, in the wrong order |
| three faults 10012, all at once | `m2` 151, `m5` 105 | `m5` 109, `m2` 90 | Loss from scrap underestimated |

## Speed

On four shared cores, eight hours on six machines (75,000 samples) with 7 causes take 1.6 s. More causes
and longer periods take longer: 3.0 s for a day with 228,000 samples. The same period again comes from a
cache.

## Repeat it

```bash
PYTHONPATH=src python benchmarks/attribution.py --seeds 20 --first-seed 10000 --misses
PYTHONPATH=src python benchmarks/attribution.py --seeds 20 --first-seed 10000 --stress "poor polling" --misses
```

`--stress` also takes `wrong cycle times`, `wrong buffer sizes`, `travel time`, `jams` and `all`. The first,
second and last row use 20 seeds, the others 10. Now that these seeds are known, a change to the engine has
to be measured with new ones.
