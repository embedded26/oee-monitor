"""Pydantic request/response models with validation rules."""

from datetime import UTC, datetime, time, timedelta
from typing import Annotated, Any, Literal
from zoneinfo import available_timezones

from pydantic import (
    AfterValidator,
    BaseModel,
    ConfigDict,
    Field,
    FiniteFloat,
    field_validator,
    model_validator,
)

from oee_monitor.db.models import DOWNTIME_REASONS, MACHINE_STATES
from oee_monitor.timeutil import as_utc

Metric = Literal["oee", "availability", "performance", "quality"]

# SQLite drops the offset when it stores a timestamp, so convert to UTC before that.
UtcDatetime = Annotated[datetime, AfterValidator(as_utc)]

CLOCK_TOLERANCE = timedelta(minutes=5)
MAX_COUNT = 1_000_000_000
MAX_WINDOW_HOURS = 8784  # a leap year


def _not_in_the_future(ts: datetime) -> datetime:
    # The newest state is taken to last until now, so one from a wrong clock would hide the rest.
    if ts > datetime.now(UTC) + CLOCK_TOLERANCE:
        raise ValueError("ts is in the future, check the clock")
    return ts


def _wall_clock(value: time) -> time:
    if value.tzinfo is not None:
        raise ValueError("must not have an offset, the time zone of the line applies")
    return value


EventTime = Annotated[UtcDatetime, AfterValidator(_not_in_the_future)]
WallTime = Annotated[time, AfterValidator(_wall_clock)]
CycleTime = Annotated[float, Field(gt=0, le=86_400)]


def _validate_weekdays(value: str) -> str:
    parts = [p.strip() for p in value.split(",") if p.strip() != ""]
    if not parts:
        raise ValueError("weekdays must contain at least one day number (0=Monday..6=Sunday)")
    for p in parts:
        if not p.isdigit() or not 0 <= int(p) <= 6:
            raise ValueError("weekdays must be comma-separated integers 0-6")
    return ",".join(dict.fromkeys(str(int(p)) for p in parts))


# --------------------------------------------------------------------------- lines & machines
def _validate_timezone(value: str) -> str:
    # Not ZoneInfo(value) alone: it reads files, and some systems have more than the IANA names.
    if value not in available_timezones():
        raise ValueError("must be an IANA time zone such as Europe/Berlin or Asia/Kolkata")
    return value


Timezone = Annotated[str, Field(max_length=64), AfterValidator(_validate_timezone)]


class LineCreate(BaseModel):
    name: str = Field(min_length=1, max_length=64, pattern=r"^[a-zA-Z0-9_.-]+$")
    description: str = Field(default="", max_length=255)
    timezone: Timezone = "UTC"


class LineUpdate(BaseModel):
    description: str | None = Field(default=None, max_length=255)
    timezone: Timezone | None = None


class LineOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    name: str
    description: str
    timezone: str


class MachineCreate(BaseModel):
    name: str = Field(min_length=1, max_length=64, pattern=r"^[a-zA-Z0-9_.-]+$")
    ideal_cycle_time_s: CycleTime
    enabled: bool = True
    position: int | None = Field(default=None, ge=1)
    buffer_after: int = Field(default=0, ge=0, le=100_000)
    travel_s: float = Field(default=0.0, ge=0, le=3600)


class MachineUpdate(BaseModel):
    ideal_cycle_time_s: CycleTime | None = None
    enabled: bool | None = None
    position: int | None = Field(default=None, ge=1)
    buffer_after: int | None = Field(default=None, ge=0, le=100_000)
    travel_s: float | None = Field(default=None, ge=0, le=3600)

    @model_validator(mode="after")
    def refuse_null(self) -> "MachineUpdate":
        """Leave a field out to keep it. Only the position can be empty."""
        empty = {name for name in self.model_fields_set if getattr(self, name) is None}
        if empty - {"position"}:
            raise ValueError(f"must not be null: {', '.join(sorted(empty - {'position'}))}")
        return self


class MachineOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    line_id: int
    name: str
    ideal_cycle_time_s: float
    enabled: bool
    position: int | None
    buffer_after: int
    travel_s: float


class ProductCreate(BaseModel):
    code: str = Field(min_length=1, max_length=32, pattern=r"^[a-zA-Z0-9_.-]+$")
    name: str = Field(min_length=1, max_length=128)
    ideal_cycle_time_s: CycleTime


class ProductOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    code: str
    name: str
    ideal_cycle_time_s: float


# --------------------------------------------------------------------------- events (ingest)
class StateEventCreate(BaseModel):
    state: Literal["RUNNING", "IDLE", "DOWN"]
    reason_code: str | None = None
    note: str = Field(default="", max_length=255)
    ts: EventTime | None = None

    @model_validator(mode="after")
    def check_reason(self) -> "StateEventCreate":
        if self.state == "DOWN":
            if self.reason_code is None:
                raise ValueError("reason_code is required when state is DOWN")
            if self.reason_code not in DOWNTIME_REASONS:
                raise ValueError(f"reason_code must be one of {DOWNTIME_REASONS}")
        elif self.reason_code is not None:
            raise ValueError("reason_code is only valid when state is DOWN")
        return self


class StateEventOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    machine_id: int
    ts: datetime
    state: str
    reason_code: str | None
    note: str


class CountEventCreate(BaseModel):
    good_count: int = Field(default=0, ge=0, le=MAX_COUNT)
    reject_count: int = Field(default=0, ge=0, le=MAX_COUNT)
    product_id: int | None = None
    ts: EventTime | None = None

    @model_validator(mode="after")
    def check_nonzero(self) -> "CountEventCreate":
        if self.good_count == 0 and self.reject_count == 0:
            raise ValueError("at least one of good_count/reject_count must be > 0")
        return self


class CountEventOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    machine_id: int
    product_id: int | None
    ts: datetime
    good_count: int
    reject_count: int


# --------------------------------------------------------------------------- shift calendar
class ShiftPatternCreate(BaseModel):
    name: str = Field(min_length=1, max_length=64)
    weekdays: str = Field(default="0,1,2,3,4,5,6")
    start_time: WallTime
    end_time: WallTime
    enabled: bool = True

    _check_weekdays = field_validator("weekdays")(_validate_weekdays)


class ShiftPatternOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    line_id: int
    name: str
    weekdays: str
    start_time: time
    end_time: time
    enabled: bool


class PlannedWindowCreate(BaseModel):
    kind: Literal["break", "maintenance"]
    label: str = Field(min_length=1, max_length=128)
    recurrence: Literal["daily", "once"]
    weekdays: str | None = None
    start_time: WallTime | None = None
    end_time: WallTime | None = None
    start_at: UtcDatetime | None = None
    end_at: UtcDatetime | None = None

    _check_weekdays = field_validator("weekdays")(
        lambda v: _validate_weekdays(v) if v is not None else v
    )

    @model_validator(mode="after")
    def check_fields(self) -> "PlannedWindowCreate":
        if self.recurrence == "daily":
            if self.start_time is None or self.end_time is None:
                raise ValueError("start_time and end_time are required for daily recurrence")
        else:
            if self.start_at is None or self.end_at is None:
                raise ValueError("start_at and end_at are required for one-off windows")
            if self.end_at <= self.start_at:
                raise ValueError("end_at must be after start_at")
        return self


class PlannedWindowOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    line_id: int
    kind: str
    label: str
    recurrence: str
    weekdays: str | None
    start_time: time | None
    end_time: time | None
    start_at: datetime | None
    end_at: datetime | None


# --------------------------------------------------------------------------- OEE results
class OeeResult(BaseModel):
    scope: Literal["machine", "line"]
    scope_id: int
    period_start: datetime
    period_end: datetime
    planned_time_s: float
    run_time_s: float
    # Part of run_time_s that rests on no report: the machine was silent until the period ended.
    unconfirmed_run_time_s: float = 0.0
    down_time_s: float
    good_count: int
    reject_count: int
    total_count: int
    unplanned_count: int  # parts made outside planned time; not part of the ratios
    ideal_cycle_time_s: float
    availability: float
    performance: float
    quality: float
    oee: float


class DowntimeReasonTotal(BaseModel):
    reason_code: str
    total_seconds: float
    occurrences: int
    share: float


class DowntimeParetoResult(BaseModel):
    machine_id: int
    period_start: datetime
    period_end: datetime
    total_downtime_s: float
    reasons: list[DowntimeReasonTotal]


class ReliabilityResult(BaseModel):
    machine_id: int
    period_start: datetime
    period_end: datetime
    failure_count: int
    total_uptime_s: float
    total_downtime_s: float
    mtbf_s: float | None
    mttr_s: float | None


# --------------------------------------------------------------------- threshold rules & findings
class ThresholdRuleCreate(BaseModel):
    machine_id: int
    metric: Metric
    threshold: float = Field(ge=0, le=1)
    window_hours: float = Field(default=8.0, gt=0, le=MAX_WINDOW_HOURS)
    enabled: bool = True


class ThresholdRuleOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    machine_id: int
    metric: str
    threshold: float
    window_hours: float
    enabled: bool


class FindingOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    machine_id: int
    rule_id: int | None
    metric: str
    threshold: float
    actual_value: float
    window_start: datetime
    window_end: datetime
    status: str
    created_at: datetime
    resolved_at: datetime | None


# --------------------------------------------------------------- signals and explanations
class ConditionCreate(BaseModel):
    signal: str = Field(min_length=1, max_length=64, pattern=r"^[a-zA-Z0-9_-]+$")
    low: FiniteFloat | None = None
    high: FiniteFloat | None = None
    affects: list[str] = Field(min_length=1, max_length=100)
    fault_codes: list[int] = Field(default=[], max_length=100)

    @model_validator(mode="after")
    def check_limits(self) -> "ConditionCreate":
        if self.low is None and self.high is None:
            raise ValueError("a condition needs at least one limit")
        if self.low is not None and self.high is not None and self.low >= self.high:
            raise ValueError("low must be below high")
        return self


class ConditionOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    line_id: int
    signal: str
    low: float | None
    high: float | None
    affects: list[str]
    fault_codes: list[int]


class SampleIn(BaseModel):
    signal: str = Field(min_length=1, max_length=128)
    ts: UtcDatetime
    value: FiniteFloat


class SampleBatch(BaseModel):
    samples: list[SampleIn] = Field(min_length=1, max_length=10_000)


class IngestResult(BaseModel):
    received: int
    stored: int  # the others were already known


class CauseOut(BaseModel):
    key: str
    kind: str
    machine: str | None
    description: str
    parts: float  # share of the lost parts; the shares add up
    oee_points: float
    alone: float  # parts recovered if only this cause had not happened
    std_error: float
    masked_by: str | None
    episodes: list[tuple[str | None, float, float]]  # machine, start and end in Unix time


class WhatIf(BaseModel):
    """Good parts for every set of removed causes. Bit i of the index stands for ``order[i]``."""

    order: list[str]
    parts: list[float]


class ExplanationOut(BaseModel):
    line: str
    period_start: datetime
    period_end: datetime
    summary: str
    ideal_parts: float
    good_parts: int
    good_parts_high: int
    oee: float
    oee_high: float
    lost_parts: float
    structural: float
    model_error: float
    low_confidence: bool
    warnings: list[str]
    unobserved_s: dict[str, float]
    causes: list[CauseOut]
    what_if: WhatIf | None
    shift: dict[str, Any]


class TraceStep(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    machine: str
    activity: str
    start: float
    end: float
    reason: str
    cause: str | None


__all__ = [
    "MACHINE_STATES",
    "DOWNTIME_REASONS",
]
