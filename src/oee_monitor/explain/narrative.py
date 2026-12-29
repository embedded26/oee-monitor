"""Puts an explanation into words. Every sentence is filled in from numbers of the result."""

from __future__ import annotations

from oee_monitor.explain.engine import Explanation
from oee_monitor.explain.model import Attribution, Kind


def describe_cause(a: Attribution) -> str:
    c = a.cause
    minutes, times = c.seconds / 60, len(c.episodes)
    often = "once" if times == 1 else f"{times} times"
    match c.kind:
        case Kind.STOP if c.code:
            return f"{c.machine} stopped with code {c.code}, {often}, {minutes:.0f} min in total"
        case Kind.STOP:
            return f"{c.machine} stopped without a code, {often}, {minutes:.0f} min in total"
        case Kind.SLOW:
            slowest = min(c.episodes, key=lambda e: e.factor)
            return f"{c.machine} ran slowly for {minutes:.0f} min: {slowest.detail}"
        case Kind.PACE:
            return (
                f"{c.machine} never reached its ideal cycle time: {c.episodes[0].detail}; "
                "check the setting"
            )
        case Kind.SCRAP:
            return f"{c.machine} rejected parts: {'; '.join(e.detail for e in c.episodes)}"
        case Kind.SUPPLY:
            return f"No material reached {c.machine} for {minutes:.0f} min"
        case Kind.OUTFEED:
            return f"Nothing could leave {c.machine} for {minutes:.0f} min"
        case Kind.FALSE_WAIT:
            return (
                f"{c.machine} waited {minutes:.0f} min although material and room were there; "
                "check its sensors"
            )
        case Kind.CONDITION:
            machines = sorted({e.machine for e in c.episodes if e.machine})
            return f"{c.signal} was outside its limits and slowed down {', '.join(machines)}"
        case Kind.UNOBSERVED:
            return "Parts are missing from a time in which no data arrived; the reason is unknown"
        case _:
            return "Small losses everywhere: slightly long cycles and normal scrap"


def summarize(result: Explanation) -> str:
    oee = f"OEE was {100 * result.oee:.1f} %"
    if result.oee_high - result.oee >= 0.001:
        oee = f"OEE was between {100 * result.oee:.1f} % and {100 * result.oee_high:.1f} %"
    text = f"{oee}: {result.good_parts} good parts of {result.ideal_parts:.0f} possible."
    named = [a for a in result.causes if a.cause.kind is not Kind.BACKGROUND and a.parts >= 0.5]
    if not named:
        return f"{text} No single cause stands out."
    top = named[0]
    text += f" The largest cause cost {top.parts:.0f} parts: {describe_cause(top)}."
    if top.masked_by:
        text += (
            f" Fixing it alone would have recovered only {max(top.alone, 0):.0f}, "
            f"because {top.masked_by} limited the line at the same time."
        )
    if result.diagnostics.low_confidence:
        text += " Confidence is low; see the diagnostics."
    return text
