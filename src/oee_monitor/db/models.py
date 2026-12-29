"""ORM models for the OEE monitor.

Domain summary
---------------
``Line`` groups one or more ``Machine`` records. Each machine reports a stream of
``StateEvent`` rows (RUNNING / IDLE / DOWN, with a reason code while DOWN) and
``CountEvent`` rows (good/reject parts produced since the previous event). A
``ShiftPattern`` describes the recurring working pattern of a line, and
``PlannedWindow`` rows describe recurring breaks or one-off maintenance windows
that reduce planned production time. ``ThresholdRule`` rows describe the
rolling-window alerting rules evaluated by the findings engine, which writes
``Finding`` rows when a rule is breached.
"""

from datetime import UTC, datetime, time

from sqlalchemy import (
    JSON,
    BigInteger,
    Boolean,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Time,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from oee_monitor.db.base import Base

#: Machine run states reported by the ingestion API / simulator.
MACHINE_STATES = ("RUNNING", "IDLE", "DOWN")

#: Downtime reason codes used while a machine is in the DOWN state.
DOWNTIME_REASONS = (
    "changeover",
    "breakdown",
    "no_material",
    "planned_maintenance",
    "operator_break",
    "other",
)


def utcnow() -> datetime:
    return datetime.now(UTC)


class Line(Base):
    __tablename__ = "lines"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    description: Mapped[str] = mapped_column(String(255), default="", nullable=False)
    # IANA name such as "Asia/Kolkata". Shift times, break times and days are in this zone.
    timezone: Mapped[str] = mapped_column(
        String(64), default="UTC", server_default="UTC", nullable=False
    )
    # Raw signals before this time were deleted, so events of that time cannot be derived again.
    samples_since: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    machines: Mapped[list["Machine"]] = relationship(
        back_populates="line", cascade="all, delete-orphan", order_by="Machine.name"
    )
    shift_patterns: Mapped[list["ShiftPattern"]] = relationship(
        back_populates="line", cascade="all, delete-orphan"
    )
    planned_windows: Mapped[list["PlannedWindow"]] = relationship(
        back_populates="line", cascade="all, delete-orphan"
    )
    conditions: Mapped[list["LineCondition"]] = relationship(
        back_populates="line", cascade="all, delete-orphan", order_by="LineCondition.signal"
    )


class Machine(Base):
    __tablename__ = "machines"
    __table_args__ = (UniqueConstraint("line_id", "name", name="uq_machine_line_name"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    line_id: Mapped[int] = mapped_column(ForeignKey("lines.id", ondelete="CASCADE"))
    name: Mapped[str] = mapped_column(String(64), nullable=False)
    # Default ideal cycle time in seconds-per-part, used when a count event does
    # not reference a product with its own ideal cycle time.
    ideal_cycle_time_s: Mapped[float] = mapped_column(Float, default=1.0, nullable=False)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    # Place in the material flow, starting at 1. Without one the machine is not part of the flow and
    # losses cannot be explained for it.
    position: Mapped[int | None] = mapped_column(Integer)
    buffer_after: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    travel_s: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    # State and count events were derived from the signals up to this time.
    projected_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    line: Mapped[Line] = relationship(back_populates="machines")
    state_events: Mapped[list["StateEvent"]] = relationship(
        back_populates="machine", cascade="all, delete-orphan", order_by="StateEvent.ts"
    )
    count_events: Mapped[list["CountEvent"]] = relationship(
        back_populates="machine", cascade="all, delete-orphan", order_by="CountEvent.ts"
    )


class Product(Base):
    __tablename__ = "products"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    code: Mapped[str] = mapped_column(String(32), unique=True, nullable=False)
    name: Mapped[str] = mapped_column(String(128), nullable=False)
    ideal_cycle_time_s: Mapped[float] = mapped_column(Float, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class StateEvent(Base):
    """A machine state change. The interval it covers runs from ``ts`` to the
    ``ts`` of the next event for the same machine (or to the query end / now for
    the most recent event)."""

    __tablename__ = "state_events"
    __table_args__ = (Index("ix_state_events_machine_ts", "machine_id", "ts"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    machine_id: Mapped[int] = mapped_column(ForeignKey("machines.id", ondelete="CASCADE"))
    ts: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)
    state: Mapped[str] = mapped_column(String(16), nullable=False)
    reason_code: Mapped[str | None] = mapped_column(String(32))
    note: Mapped[str] = mapped_column(String(255), default="", nullable=False)
    # Derived from raw signals, and derived again if one of them arrives late.
    derived: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)

    machine: Mapped[Machine] = relationship(back_populates="state_events")


class CountEvent(Base):
    """Part-count report: good/reject parts produced since the previous event
    (or since the machine started running, for the first event of a run)."""

    __tablename__ = "count_events"
    __table_args__ = (Index("ix_count_events_machine_ts", "machine_id", "ts"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    machine_id: Mapped[int] = mapped_column(ForeignKey("machines.id", ondelete="CASCADE"))
    product_id: Mapped[int | None] = mapped_column(ForeignKey("products.id", ondelete="SET NULL"))
    ts: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)
    good_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    reject_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    derived: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)

    machine: Mapped[Machine] = relationship(back_populates="count_events")
    product: Mapped[Product | None] = relationship()


class ShiftPattern(Base):
    """A recurring shift for a line, e.g. 'Shift A' 06:00-14:00 on weekdays 0-4
    (Monday=0). Shifts may cross midnight (``end_time`` < ``start_time``)."""

    __tablename__ = "shift_patterns"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    line_id: Mapped[int] = mapped_column(ForeignKey("lines.id", ondelete="CASCADE"))
    name: Mapped[str] = mapped_column(String(64), nullable=False)
    # Comma-separated weekday numbers, Monday=0 .. Sunday=6, e.g. "0,1,2,3,4".
    weekdays: Mapped[str] = mapped_column(String(32), nullable=False, default="0,1,2,3,4,5,6")
    start_time: Mapped[time] = mapped_column(Time, nullable=False)
    end_time: Mapped[time] = mapped_column(Time, nullable=False)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)

    line: Mapped[Line] = relationship(back_populates="shift_patterns")


class PlannedWindow(Base):
    """A recurring break (e.g. daily lunch) or a one-off planned-maintenance
    window. Time that falls inside a planned window is excluded from planned
    production time, regardless of reported machine state."""

    __tablename__ = "planned_windows"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    line_id: Mapped[int] = mapped_column(ForeignKey("lines.id", ondelete="CASCADE"))
    kind: Mapped[str] = mapped_column(String(16), nullable=False)  # "break" | "maintenance"
    label: Mapped[str] = mapped_column(String(128), nullable=False)
    recurrence: Mapped[str] = mapped_column(String(8), nullable=False)  # "daily" | "once"

    # Daily recurring windows (e.g. a 30 minute lunch break every weekday).
    weekdays: Mapped[str | None] = mapped_column(String(32))
    start_time: Mapped[time | None] = mapped_column(Time)
    end_time: Mapped[time | None] = mapped_column(Time)

    # One-off windows (e.g. a specific planned-maintenance outage).
    start_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    end_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    line: Mapped[Line] = relationship(back_populates="planned_windows")


class LineCondition(Base):
    """A shared condition with limits, such as compressed air pressure, and the machines that depend
    on it. Used to recognise one cause behind losses on several machines."""

    __tablename__ = "line_conditions"
    __table_args__ = (UniqueConstraint("line_id", "signal", name="uq_condition_line_signal"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    line_id: Mapped[int] = mapped_column(ForeignKey("lines.id", ondelete="CASCADE"))
    signal: Mapped[str] = mapped_column(String(64), nullable=False)
    low: Mapped[float | None] = mapped_column(Float)
    high: Mapped[float | None] = mapped_column(Float)
    affects: Mapped[list[str]] = mapped_column(JSON, nullable=False)  # machine names
    fault_codes: Mapped[list[int]] = mapped_column(JSON, default=list, nullable=False)

    line: Mapped[Line] = relationship(back_populates="conditions")


class SignalSample(Base):
    """One raw value from a PLC, stored when it changed. ``signal`` is ``<machine>.<name>``, or the
    name of a line condition. Rows are never updated, so an explanation can cite them."""

    __tablename__ = "signal_samples"
    __table_args__ = (UniqueConstraint("line_id", "signal", "ts", name="uq_sample_signal_ts"),)

    # 64 bits, because a sample that is sent again uses up an id on PostgreSQL as well.
    id: Mapped[int] = mapped_column(BigInteger().with_variant(Integer, "sqlite"), primary_key=True)
    line_id: Mapped[int] = mapped_column(ForeignKey("lines.id", ondelete="CASCADE"))
    signal: Mapped[str] = mapped_column(String(128), nullable=False)
    ts: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    value: Mapped[float] = mapped_column(Float, nullable=False)


class ThresholdRule(Base):
    """A rolling-window alerting rule: flag a machine when ``metric`` drops
    below ``threshold`` over the trailing ``window_hours``."""

    __tablename__ = "threshold_rules"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    machine_id: Mapped[int] = mapped_column(ForeignKey("machines.id", ondelete="CASCADE"))
    metric: Mapped[str] = mapped_column(String(16), nullable=False)  # oee|availability|...
    threshold: Mapped[float] = mapped_column(Float, nullable=False)
    window_hours: Mapped[float] = mapped_column(Float, nullable=False, default=8.0)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    machine: Mapped[Machine] = relationship()


class Finding(Base):
    """A recorded threshold breach, similar in spirit to an alarm."""

    __tablename__ = "findings"
    __table_args__ = (Index("ix_findings_machine_status", "machine_id", "status"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    machine_id: Mapped[int] = mapped_column(ForeignKey("machines.id", ondelete="CASCADE"))
    rule_id: Mapped[int | None] = mapped_column(
        ForeignKey("threshold_rules.id", ondelete="SET NULL")
    )
    metric: Mapped[str] = mapped_column(String(16), nullable=False)
    threshold: Mapped[float] = mapped_column(Float, nullable=False)
    actual_value: Mapped[float] = mapped_column(Float, nullable=False)
    window_start: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    window_end: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    status: Mapped[str] = mapped_column(String(16), default="open", nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    machine: Mapped[Machine] = relationship()
