"""Polls the simulated line the way the telemetry gateway polls real PLCs."""

from __future__ import annotations

import random
from collections.abc import Sequence
from dataclasses import dataclass

from oee_monitor.plant.faults import Fault, TelemetryGap
from oee_monitor.plant.line import PlantConfig, PlantLine

UTILITY_DEADBAND = 0.05
UTILITY_KEEPALIVE_S = 60.0


@dataclass(frozen=True)
class Recording:
    """Samples as (signal, seconds since start, value), ordered by time, and the true output."""

    samples: list[tuple[str, float, float]]
    good_out: int
    truth: PlantLine


def run(config: PlantConfig, faults: Sequence[Fault], duration_s: float) -> PlantLine:
    """Run without recording, to learn the true output."""
    line = PlantLine(config, faults)
    while line.now < duration_s:
        line.step()
    return line


def record(
    config: PlantConfig,
    faults: Sequence[Fault],
    duration_s: float,
    poll_s: float = 1.0,
    drop: float = 0.002,
) -> Recording:
    """Run the line and store a sample whenever a polled value has changed.

    The machines are polled one after the other with a little jitter, and a poll fails now and then,
    so two machines are never seen at exactly the same moment.
    """
    line = PlantLine(config, faults)
    rng = random.Random(f"{config.seed}/poll")
    gaps = [f for f in faults if isinstance(f, TelemetryGap)]
    samples: list[tuple[str, float, float]] = []
    last: dict[str, float] = {}
    last_time: dict[str, float] = {}
    names = [m.name for m in config.machines]
    due = [poll_s * (i + 1) / (len(names) + 1) for i in range(len(names))]
    utilities_due = 0.0
    while line.now < duration_s:
        line.step()
        for i, name in enumerate(names):
            if line.now < due[i]:
                continue
            due[i] += poll_s * rng.uniform(0.9, 1.1)
            if rng.random() < drop or _lost(gaps, name, line.now):
                continue
            for signal, value in line.registers(i).items():
                key = f"{name}.{signal}"
                if last.get(key) != value:
                    last[key] = value
                    samples.append((key, line.now, float(value)))
        if line.now >= utilities_due:
            utilities_due += poll_s
            if _lost(gaps, None, line.now):
                continue
            for signal in config.utilities:
                value = line.utility(signal) + rng.gauss(0.0, 0.01)
                stale = line.now - last_time.get(signal, -1e9) >= UTILITY_KEEPALIVE_S
                if stale or abs(value - last[signal]) >= UTILITY_DEADBAND:
                    last[signal], last_time[signal] = value, line.now
                    samples.append((signal, line.now, round(value, 3)))
    return Recording(samples, line.good_out, line)


def _lost(gaps: Sequence[TelemetryGap], machine: str | None, t: float) -> bool:
    return any(
        g.start <= t < g.start + g.duration and (g.machine is None or g.machine == machine)
        for g in gaps
    )
