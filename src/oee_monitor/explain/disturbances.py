"""Finds what each machine did by itself, as opposed to what its neighbours forced on it."""

from __future__ import annotations

from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass, replace

import numpy as np

from oee_monitor.explain.flow import Flow
from oee_monitor.explain.model import (
    Cause,
    ConditionSpec,
    Episode,
    Interval,
    Kind,
    Ledger,
    LineSpec,
    Sample,
)
from oee_monitor.explain.segmentation import noise_variance, split_by_mean
from oee_monitor.explain.signals import Counter, value_at
from oee_monitor.explain.timeline import Activity, Segment

SLOW_RATIO = 1.07  # slower than this against the ideal cycle is a cause of its own
MAX_PACE = 1.15  # up to here, a constant ratio is a matter of the setting
SCRAP_SHARE = 0.03
MIN_SECONDS = 5.0  # shorter events of one kind, taken together, belong to the background
_MIN_PARTS = 10
_LONG_GAP = 10  # cycles
BACKGROUND = "background"


@dataclass(frozen=True)
class Observed:
    """Everything the later steps need to know about the shift."""

    spec: LineSpec
    window: Interval
    planned: tuple[Interval, ...]
    ledger: Ledger
    timelines: list[list[Segment]]
    good: list[Counter]
    reject: list[Counter]
    flow: Flow

    def share(self, mask: np.ndarray, start: float, end: float) -> float:
        return float(mask[self.flow.slice(start, end)].mean())

    def stopped(self, i: int, start: float, end: float) -> float:
        """Share of the time in which machine ``i`` was stopped, not counting waits."""
        still = sum(
            max(0.0, min(s.end, end) - max(s.start, start))
            for s in self.timelines[i]
            if s.activity is Activity.STOP
        )
        return still / (end - start)


def find_causes(shift: Observed) -> list[Cause]:
    found: dict[str, _Draft] = {}

    def add(key: str, kind: Kind, episode: Episode, **about: object) -> None:
        found.setdefault(key, _Draft(kind, about)).episodes.append(episode)

    for i in range(len(shift.spec.machines)):
        _find_stops_and_waits(shift, i, add)
        _find_slow_running(shift, i, add)
        _find_scrap(shift, i, add)
    _merge_shared_conditions(shift, found)

    small = [k for k, d in found.items() if k != BACKGROUND and d.seconds < MIN_SECONDS]
    for key in small:
        draft = found.pop(key)
        found.setdefault(BACKGROUND, _Draft(Kind.BACKGROUND, {})).episodes += draft.episodes
    return [d.build(key) for key, d in found.items()]


Add = Callable[..., None]


class _Draft:
    def __init__(self, kind: Kind, about: dict[str, object]) -> None:
        self.kind = kind
        self.about = about
        self.episodes: list[Episode] = []

    @property
    def seconds(self) -> float:
        return sum(e.seconds for e in self.episodes)

    def build(self, key: str) -> Cause:
        episodes = tuple(sorted(self.episodes, key=lambda e: (e.start, e.machine or "")))
        return Cause(key, self.kind, episodes=episodes, **self._about())  # type: ignore[arg-type]

    def _about(self) -> dict[str, object]:
        return {"machine": None, **self.about}


def _cite(*samples: Sample | None) -> tuple[Sample, ...]:
    return tuple(dict.fromkeys(s for s in samples if s is not None))


def _clip(intervals: Iterable[Interval], start: float, end: float) -> list[Interval]:
    clipped = (Interval(max(iv.start, start), min(iv.end, end)) for iv in intervals)
    return [iv for iv in clipped if iv.seconds > 0]


# ------------------------------------------------------------------ stops, waiting and silence
def _find_stops_and_waits(shift: Observed, i: int, add: Add) -> None:
    machine = shift.spec.machines[i].name
    timeline = shift.timelines[i]
    for n, segment in enumerate(timeline):
        for part in _clip(shift.planned, segment.start, segment.end):
            evidence = _cite(segment.opened_by, segment.closed_by)
            stopped = Episode(machine, part.start, part.end, 0.0, evidence=evidence)
            if segment.activity is Activity.STOP:
                key = f"stop:{machine}:{segment.code}"
                add(key, Kind.STOP, stopped, machine=machine, code=segment.code)
            elif segment.activity is Activity.WAIT:
                _find_own_waiting(shift, i, stopped, add)
            elif segment.activity is Activity.UNOBSERVED:
                before = timeline[n - 1] if n else None
                after = timeline[n + 1] if n + 1 < len(timeline) else None
                _judge_silence(shift, i, part, (before, after), add)


def _find_own_waiting(shift: Observed, i: int, wait: Episode, add: Add) -> None:
    """Keep waiting that no neighbour explains. The twin reproduces the rest by itself."""
    flow, last = shift.flow, len(shift.spec.machines) - 1
    if i > 0 and shift.share(flow.starved(i), wait.start, wait.end) >= 0.5:
        return
    if i < last and shift.share(flow.blocked(i), wait.start, wait.end) >= 0.5:
        return
    if wait.seconds < MIN_SECONDS:
        return
    # The stock is not always known for certain. If it may have been at the end of the buffer and
    # the neighbour on that side was stopped, the neighbour is the likelier reason. A neighbour
    # that only waits does not count, or two machines could each be excused by the other.
    if i > 0 and shift.stopped(i - 1, wait.start, wait.end) >= 0.5:
        if shift.share(flow.starved(i, possibly=True), wait.start, wait.end) >= 0.5:
            return
    if i < last and shift.stopped(i + 1, wait.start, wait.end) >= 0.5:
        if shift.share(flow.blocked(i, possibly=True), wait.start, wait.end) >= 0.5:
            return
    machine = shift.spec.machines[i].name
    if i == 0:
        add("supply", Kind.SUPPLY, wait, machine=machine)
    elif i == last:
        add("outfeed", Kind.OUTFEED, wait, machine=machine)
    else:
        add(f"false_wait:{machine}", Kind.FALSE_WAIT, wait, machine=machine)


def _judge_silence(
    shift: Observed, i: int, gap: Interval, around: tuple[Segment | None, Segment | None], add: Add
) -> None:
    """Counters keep counting while nobody reads them, so the parts made in a gap are known.

    If the machine made what it should have, nothing was lost. If the same stop is seen on both
    sides and no part was made, the stop went on. Otherwise production is missing for an unknown
    reason, and the result says so.
    """
    spec = shift.spec.machines[i]
    counted = [c.at(np.array([gap.start, gap.end])) for c in (shift.good[i], shift.reject[i])]
    made = float(sum(c[1] - c[0] for c in counted))
    # After a restart of the counter only a range is known. The benefit of the doubt goes to the
    # machine: a loss is claimed only if even the highest possible number is too low.
    steps = shift.good[i].steps + shift.reject[i].steps
    made += sum(s.high - s.low for s in steps if gap.start < s.after.ts <= gap.end)
    evidence = _cite(
        *(
            value_at(shift.ledger.machine(spec.name, signal), t)
            for signal in ("good_total", "reject_total")
            for t in (gap.start, gap.end)
        )
    )
    before, after = around
    if made == 0 and before and after and before.activity is after.activity:
        if before.activity is Activity.WAIT:
            return
        if before.activity is Activity.STOP and before.code == after.code:
            stop = Episode(
                spec.name,
                gap.start,
                gap.end,
                0.0,
                "not observed, but stopped before and after, and no part was made",
                _cite(before.opened_by, after.closed_by, *evidence),
            )
            key = f"stop:{spec.name}:{before.code}"
            add(key, Kind.STOP, stop, machine=spec.name, code=before.code)
            return
    # A fast machine is paced by the slowest one, so that pace is what can be expected here.
    pace = shift.spec.constraint_cycle_s
    if made * pace / gap.seconds >= 0.92 - 2 * pace / gap.seconds:
        return
    rate = min(1.0, made * spec.ideal_cycle_s / gap.seconds)
    flow = shift.flow
    ends = [(t, t + flow.step_s) for t in (gap.start - flow.step_s, gap.end)]
    ends = [e for e in ends if shift.window.start <= e[0] < shift.window.end]
    if i > 0 and ends and all(shift.share(flow.starved(i), *e) for e in ends):
        return
    if i < len(shift.spec.machines) - 1 and ends:
        if all(shift.share(flow.blocked(i), *e) for e in ends):
            return
    detail = f"{made:.0f} parts counted across the gap"
    episode = Episode(spec.name, gap.start, gap.end, rate, detail, evidence)
    add("unobserved", Kind.UNOBSERVED, episode)


# ------------------------------------------------------------------------------- slow running
def _find_slow_running(shift: Observed, i: int, add: Add) -> None:
    """Measure the cycle time where no neighbour limits the machine, and find where it changed."""
    spec, flow = shift.spec.machines[i], shift.flow
    free = flow.unhindered(i)
    running = np.zeros_like(free)
    for s in shift.timelines[i]:
        where = flow.slice(s.start, s.end)
        if s.activity is Activity.RUN:
            running[where] = True
        elif s.activity is not Activity.STOP:
            free[where] = False

    times = np.union1d(shift.good[i].times, shift.reject[i].times)
    totals = shift.good[i].at(times) + shift.reject[i].at(times)
    changed = np.flatnonzero(np.diff(totals) > 0) + 1
    if len(changed) < 2:
        return
    times, totals = times[changed], totals[changed]
    index = np.clip(np.searchsorted(flow.grid, times), 0, len(flow.grid) - 1)
    run_seconds = np.concatenate([[0.0], np.cumsum(running * flow.step_s)])
    limited = np.concatenate([[0], np.cumsum(~free)])
    a, b = index[:-1], index[1:]
    parts = np.diff(totals)
    stopped = (b - a) * flow.step_s - (run_seconds[b] - run_seconds[a])
    work = np.diff(times) - stopped
    usable = (limited[b] == limited[a]) & (work > 0)
    if usable.sum() < 2 * _MIN_PARTS:
        return
    cycles = (work / parts)[usable]
    starts, ends = times[:-1][usable], times[1:][usable]

    def kept_pace(a: float, b: float, ratio: float) -> bool:
        """Did the machine work too fast between ``a`` and ``b`` to have been this slow?"""
        where = flow.slice(a, b)
        ran = run_seconds[where.stop] - run_seconds[where.start]
        made = flow.done[i, where.stop - 1] - flow.done[i, where.start]
        return ran > 0 and (made + 1) * spec.ideal_cycle_s * ratio > 1.05 * ran

    weights = parts[usable]

    def ratio_of(p: int, q: int) -> float:
        return float(np.average(cycles[p:q], weights=weights[p:q])) / spec.ideal_cycle_s

    # Two measurements can lie far apart in time. They belong to one piece only if the parts made in
    # between do not contradict its speed.
    pieces: list[tuple[int, int]] = []
    for p, q in split_by_mean(cycles, noise_variance(cycles), _MIN_PARTS):
        ratio = ratio_of(p, q)
        gaps = [
            k
            for k in range(p + 1, q)
            if starts[k] - ends[k - 1] > _LONG_GAP * spec.ideal_cycle_s
            and kept_pace(ends[k - 1], starts[k], ratio)
        ]
        cuts = [p, *gaps, q]
        pieces += [(x, y) for x, y in zip(cuts, cuts[1:], strict=False) if y - x >= _MIN_PARTS // 2]
    ratios = [ratio_of(p, q) for p, q in pieces]
    edges = [
        shift.window.start,
        *(t for p, q in pieces for t in (starts[p], ends[q - 1])),
        shift.window.end,
    ]

    # What the machine loses all the time is not part of the loss while it ran slowly.
    usual = _usual_ratio([(r, q - p) for (p, q), r in zip(pieces, ratios, strict=True)])
    limit = max(SLOW_RATIO, SLOW_RATIO * usual)

    counter = shift.ledger.machine(spec.name, "good_total")
    for n, ((p, q), ratio) in enumerate(zip(pieces, ratios, strict=True)):
        if ratio <= 1.0:
            continue
        start, end = float(starts[p]), float(ends[q - 1])
        slow = ratio > limit
        # Next to a piece lies time in which a neighbour set the pace. The piece reaches half way
        # to the next one, or to the end of the window, unless the parts made there rule that out.
        before = edges[2 * n] if n == 0 else (edges[2 * n] + start) / 2
        after = edges[2 * n + 3] if n == len(pieces) - 1 else (edges[2 * n + 3] + end) / 2
        if not (slow and kept_pace(before, start, ratio)):
            start = before
        if not (slow and kept_pace(end, after, ratio)):
            end = after
        evidence = _cite(value_at(counter, starts[p]), value_at(counter, ends[q - 1]))
        measured = (
            f"{ratio * spec.ideal_cycle_s:.2f} s per part instead of {spec.ideal_cycle_s:g} s"
        )
        episode = Episode(spec.name, float(start), float(end), 1 / ratio, measured, evidence)
        if slow:
            slowed = replace(episode, factor=usual / ratio)
            add(f"slow:{spec.name}", Kind.SLOW, slowed, machine=spec.name)
            episode = replace(episode, factor=1 / usual, detail="the usual pace of this machine")
        if usual > SLOW_RATIO:
            add(f"pace:{spec.name}", Kind.PACE, episode, machine=spec.name)
        elif episode.factor < 1.0:
            add(BACKGROUND, Kind.BACKGROUND, episode)


def _usual_ratio(measured: list[tuple[float, int]]) -> float:
    """Cycle time of the machine at its best in this period, against the ideal cycle time.

    ``measured`` holds the ratio and the number of measurements of each piece. A ratio far above one
    in all of them is slow running that lasted the whole period and not the usual pace.
    """
    enough = 0.05 * sum(n for _, n in measured)
    best = min((r for r, n in measured if n >= enough), default=1.0)
    if best > MAX_PACE:
        return 1.0
    near = [(r, n) for r, n in measured if r <= max(SLOW_RATIO, 1.03 * best)]
    return max(1.0, sum(r * n for r, n in near) / sum(n for _, n in near)) if near else 1.0


# -------------------------------------------------------------------------------------- scrap
def _find_scrap(shift: Observed, i: int, add: Add) -> None:
    name = shift.spec.machines[i].name
    good, reject = shift.good[i], shift.reject[i]
    if reject.totals[-1] <= 0:
        return
    total = good.totals[-1] + reject.totals[-1]
    # One entry per part in the order they were made; the entry is 1 for a rejected part.
    rejected_at = np.zeros(int(total) + 1)
    steps = np.diff(reject.totals)
    for t, count in zip(reject.times[1:][steps > 0], steps[steps > 0], strict=True):
        made = int(good.at(t) + reject.at(t))
        rejected_at[max(0, made - int(count)) : made] = 1
    flags = rejected_at[: int(total)]
    share = float(flags.mean())
    pieces = split_by_mean(flags, max(share * (1 - share), 1e-6), 20, penalty=5.0)
    times = np.union1d(good.times, reject.times)
    totals = good.at(times) + reject.at(times)
    for p, q in pieces:
        rate = float(flags[p:q].mean())
        if rate <= 0:
            continue
        start = shift.window.start if p == 0 else float(times[np.searchsorted(totals, p)])
        end = shift.window.end
        if q < total:
            end = float(times[np.searchsorted(totals, q)])
        series = shift.ledger.machine(name, "reject_total")
        evidence = _cite(value_at(series, start), value_at(series, end))
        detail = f"{flags[p:q].sum():.0f} of {q - p} parts rejected"
        episode = Episode(name, start, end, 1.0, detail, evidence, scrap=rate)
        if rate >= SCRAP_SHARE:
            add(f"scrap:{name}", Kind.SCRAP, episode, machine=name)
        else:
            add(BACKGROUND, Kind.BACKGROUND, episode)


# -------------------------------------------------------------------------- shared conditions
def excursions(ledger: Ledger, condition: ConditionSpec, window: Interval) -> list[Episode]:
    """Times in which the condition was outside its limits, with the samples that show it."""
    out: list[Episode] = []
    opened: Sample | None = None
    for s in ledger.series(condition.signal).samples:
        if s.ts > window.end:
            break
        if condition.violated(s.value):
            opened = opened or s
        elif opened is not None:
            if s.ts > window.start:
                start = max(opened.ts, window.start)
                out.append(Episode(None, start, s.ts, 1.0, evidence=(opened, s)))
            opened = None
    if opened is not None:
        start = max(opened.ts, window.start)
        out.append(Episode(None, start, window.end, 1.0, evidence=(opened,)))
    return out


def _merge_shared_conditions(shift: Observed, found: dict[str, _Draft]) -> None:
    """Move episodes that a shared condition explains to one cause: the condition.

    An episode is explained if the machine depends on the condition, most of the episode lies
    inside an excursion, and it did not begin before it. A stop with a fault code already names its
    cause and is only moved if the code is listed for the condition.
    """
    for condition in shift.spec.conditions:
        outside = excursions(shift.ledger, condition, shift.window)
        moved: list[Episode] = []
        for draft in found.values():
            coded = draft.about.get("code") not in (None, 0, *condition.fault_codes)
            if draft.kind not in (Kind.STOP, Kind.SLOW) or coded:
                continue
            explained = [e for e in draft.episodes if _explained(shift.spec, condition, e, outside)]
            moved += explained
            draft.episodes = [e for e in draft.episodes if e not in explained]
        if moved:
            used = [x for x in outside if any(_overlap(e, x) > 0 for e in moved)]
            draft = _Draft(
                Kind.CONDITION,
                {
                    "signal": condition.signal,
                    "evidence": _cite(*(s for x in used for s in x.evidence)),
                },
            )
            draft.episodes = moved
            found[f"condition:{condition.signal}"] = draft
    for key in [k for k, d in found.items() if not d.episodes]:
        del found[key]


def _overlap(a: Episode, b: Episode) -> float:
    return max(0.0, min(a.end, b.end) - max(a.start, b.start))


def _explained(
    spec: LineSpec, condition: ConditionSpec, episode: Episode, outside: Sequence[Episode]
) -> bool:
    if episode.machine not in condition.affects:
        return False
    cycle = next(m.ideal_cycle_s for m in spec.machines if m.name == episode.machine)
    blur = 30.0 + 5 * cycle  # the start of slow running is only known to within a few parts
    return any(
        _overlap(episode, x) >= 0.6 * episode.seconds and episode.start >= x.start - blur
        for x in outside
    )
