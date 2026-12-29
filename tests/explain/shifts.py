"""Small recorded shifts for the tests. The plant is seeded, so every run is the same."""

from functools import lru_cache

from oee_monitor.explain.engine import Explanation, explain
from oee_monitor.explain.model import ConditionSpec, Interval, LineSpec, MachineSpec, Sample
from oee_monitor.plant.faults import Fault
from oee_monitor.plant.line import MachineConfig, PlantConfig
from oee_monitor.plant.recorder import Recording, record

HOUR = 3600.0
PLANT = PlantConfig(
    machines=(
        MachineConfig("filler", 3.6, buffer_after=30),
        MachineConfig("capper", 3.5, buffer_after=15),
        MachineConfig("labeller", 4.0, buffer_after=15),
        MachineConfig("packer", 3.4),
    ),
    utilities={"air_pressure": 6.0},
    seed=3,
)
LINE = LineSpec(
    "line-1",
    tuple(MachineSpec(m.name, m.cycle_s, m.buffer_after) for m in PLANT.machines),
    (ConditionSpec("air_pressure", ("filler", "capper"), low=5.0),),
)


@lru_cache
def recorded(*faults: Fault, hours: float = 2.0) -> Recording:
    return record(PLANT, faults, hours * HOUR)


def samples_of(recording: Recording) -> list[Sample]:
    return [Sample(*s) for s in recording.samples]


@lru_cache
def explained(*faults: Fault, hours: float = 2.0) -> Explanation:
    window = Interval(0.0, hours * HOUR)
    return explain(LINE, samples_of(recorded(*faults, hours=hours)), window)


def parts_by_cause(result: Explanation) -> dict[str, float]:
    return {a.cause.key: a.parts for a in result.causes}
