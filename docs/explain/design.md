# Explaining a loss of OEE: design

Status: written before the code. [What the measurements changed](#what-the-measurements-changed) lists
where the code now differs from the first plan. Results are in [results.md](results.md).

## The question

A dashboard shows that a line ran at 71 % OEE. The next question is always "why?", and the usual
answer is a Pareto chart of downtime. On a line with buffers that chart is often wrong:

- **The loudest stop may cost nothing.** A 20 minute stop on a machine with a full buffer after it
  can be absorbed completely.
- **The machine that looks idle is usually a victim.** It waits because of a machine two stations
  away.
- **Losses hide each other.** When two machines stop at the same time, repairing either one alone
  recovers nothing, so "what if it had not happened?" gives zero for both.
- **The data can be at fault.** A gateway that was offline for 15 minutes looks like a machine that
  kept its last state for 15 minutes.

The goal is a number for each cause, a sum that matches the loss exactly, and a path from each
number to the PLC samples it rests on.

## What already exists

| Work | What it does | What is left open here |
|---|---|---|
| Downtime Pareto (this service, most OEE products) | Ranks stops by duration | Ignores buffers, waiting and masking |
| Opportunity window and permanent production loss, e.g. [Li, Chang, Xiao, Arinez 2022](https://par.nsf.gov/servlets/purl/10337467) | Loss per downtime event on a serial line from buffer levels | Overlapping events: an interval goes to the smallest window and ties are split evenly by convention |
| [Saretzky, Engel, Ansari 2025](https://orbilu.uni.lu/handle/10993/67984) | Walks a causal graph back to the first anomalous sensor | Names a cause, does not size its share of the loss |
| [Gram, Sai, Bauernhansl 2024](https://arxiv.org/abs/2407.21503) | Ensemble of learned models scores PLC signals | Correlation; no material flow |
| [Counterfactual Shapley value, 2022](https://arxiv.org/abs/2208.08399) | Shares a metric change between inputs | General method, not applied to line flow |
| [WO2008116282A1](https://patents.google.com/patent/WO2008116282A1/en) | Separates starved and blocked time from a station's own losses | Historical measure, no "what if" found in the part that was read |
| [Modeling the Root Causes of Production Line Stoppages by Leveraging Downtime History and Buffer Dynamics](https://link.springer.com/chapter/10.1007/978-3-032-21654-0_4) | By its title the closest work: stoppage causes from downtime history and buffers | Behind a paywall and **not read**, so it may cover part of this |
| [Data lineage for industrial KPIs](https://www.isa.org/web/acom/article/data-lineage-challenge-what-to-do-about-it) | Argues that KPIs need lineage | No recomputation from the lineage |

Each ingredient is known: opportunity windows, Shapley values, fluid line models, lineage. **What this
project adds is the combination**: a line model rebuilt only from ordinary PLC signals, a loss split
that adds up exactly even when causes mask each other, and a certificate that a separate program can
check from the cited samples alone. The search was a few hours of web reading, not a systematic
review, so "we found no open implementation of this combination" is the strongest claim made.

## Input

Per machine: `state` (PackML state number), `fault_code`, `good_total`, `reject_total`, `heartbeat`.
Per line, optionally: condition signals such as compressed air pressure, with limits and the machines
that depend on them. Fixed data: machine order, ideal cycle times, buffer sizes, travel times between
machines, shift calendar.

A PLC normally reports only that it is *waiting*, not for which neighbour. It is not assumed to know.

## Pipeline

```mermaid
flowchart LR
    S[Samples] --> T[Timeline<br/>every second of every machine<br/>is in one state]
    T --> F[Material flow<br/>buffer levels from counters]
    F --> D[Disturbances<br/>what each machine did<br/>by itself]
    D --> C[Causes<br/>shared conditions merged]
    C --> W[Line twin<br/>replayed with and without<br/>each set of causes]
    W --> A[Shapley split<br/>adds up exactly]
    A --> P[Certificate<br/>cites samples]
    P --> V[Independent verifier]
```

1. **Timeline.** Samples become segments that partition the window. If a machine sent nothing for
   longer than the liveness limit, that time is `unobserved`. It is never assumed to be the last state.
2. **Material flow.** The number of parts between machines *i* and *i+1* is
   `W = W0 + good[i] - good[i+1] - reject[i+1]`. `W0` is not measured, but `0 <= W <= capacity` at every
   moment, so the counters themselves confine it to a range. An empty range means that counters and
   configuration disagree, and that is reported instead of hidden.
3. **Disturbances.** Waiting with an empty buffer before the machine, or a full one after it, is
   *induced* and dropped here: the twin has to reproduce it. What remains is what the machine did by
   itself: stops, waiting although material was there, slow running and scrap. Slow running is measured
   only while neither neighbour limits the machine, because otherwise a fast machine that is paced by a
   slow one looks slow.
4. **Causes.** Disturbances with the same machine and code are one cause. Disturbances on several
   machines that lie inside an excursion of a shared condition, and do not start before it, become one
   cause: the condition.
5. **Twin.** A fluid model of the line. Machine *i* has a capability `a_i(t)` between 0 and 1, and
   buffers limit the flow. Removing a cause sets the capability back to 1 in its intervals. The model is
   stepped for all combinations of causes at once as array operations.
6. **Split.** With `v(S)` the output when the causes in `S` are removed, each cause gets its Shapley
   value. The values sum to `v(all) - v(none)` by construction. Up to 10 causes this is exact. Above
   that, permutations are sampled and the standard error is reported.
7. **Certificate.** A JSON document with the claims, the cited samples and a digest of the input.

## Accounting identity

```
ideal parts - good parts  =  sum of causes  +  structural  +  model error
```

`structural` is what the undisturbed twin cannot reach, for example while empty buffers fill.
`model error` is the difference between the twin with all disturbances and the counted output. It is
always shown. If it exceeds 3 % of the ideal output, the explanation is marked `low_confidence`.

## Independence of the test

The twin must not be graded by a copy of itself. The plant used in tests (`oee_monitor.plant`) is a
separate discrete simulator: single parts, random cycle times, blocking after service, PLC scan,
polling and lost samples. It shares no code with the twin. The true loss of a fault is measured by
running the *plant* again with the same random numbers and without that fault.

## Decisions

| Decision | Alternative | Reason |
|---|---|---|
| Part of `oee-monitor` | New repository | It extends this service's domain and reuses its calendar, API and CI. The package has no imports from the rest, so it can be split off later |
| Gateway is not changed | New event type in the gateway | Its REST history already has everything, and a consumer should not need a special producer |
| Pull history from the gateway | Subscribe to MQTT | A pull can be repeated and resumes after an outage; a missed MQTT message is lost |
| Fluid twin | Part-by-part twin | Handles slow running and scrap as rates, evaluates all combinations together, and is not the test plant's model |
| Deterministic rules | Learned model | Every step can be cited and checked, and no training faults are needed |

## Limits known in advance

Serial lines only: no parallel machines, rework loops or product mix. Two causes that always occur
together cannot be told apart from data. Silences shorter than the liveness limit are not noticed. The
verifier checks the arithmetic, the evidence and that no reading of the output was left out. It does
not check that the twin is a good model of the line; the stated model error does.

## What the measurements changed

| First plan | What happened | Now |
|---|---|---|
| Buffer sizes are configured | With sizes 20 % off, polling at 2.5 s and conveyors, 25 of 64 test shifts blamed something harmless | A record that shows a buffer both empty and full shows its size too, and that size is used |
| Counters of two machines are compared directly | They are read at different moments, so the stock seemed to leave the buffer | The usual lag is measured per machine and allowed for |
| Parts reach the next machine at once | Conveyor time looked like missing material | `travel_s` per machine |
| A wait that no neighbour explains is the machine's own fault | A stock that is off by two parts turned a victim into a culprit | If the neighbour on that side stood still, it is the likelier reason |
| The stock at the start is the middle of its range | Wrong whenever the stock hardly moves | The machine that began to wait first tells an empty buffer from a full one |
| Running 7 % below the ideal cycle time is slow running | An ideal cycle time set too low gives the same picture, all day | If the machine never was faster, the setting is questioned (`pace`) |
| Shapley values are needed to find the main cause | Removing one cause at a time finds it as often | The split is kept for the **size** of a loss when causes overlap |
| A counter that jumps ahead counted parts | Linking two lines by mistake gave 3 billion parts | A jump the machine cannot make is unknown, not production |
