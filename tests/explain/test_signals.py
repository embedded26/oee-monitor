import pytest
from hypothesis import given
from hypothesis import strategies as st

from oee_monitor.explain.model import Interval, Ledger, Sample
from oee_monitor.explain.signals import decode_counter, decode_step
from oee_monitor.explain.timeline import Activity, activity_of, machine_timeline
from tests.explain.shifts import LINE

CYCLE = 2.0


def step(before, after, seconds=60.0):
    return decode_step(Sample("c", 0.0, before), Sample("c", seconds, after), CYCLE)


@given(
    bits=st.sampled_from([16, 32]),
    start=st.integers(0, 2**32 - 1),
    made=st.lists(st.integers(0, 25), min_size=1, max_size=40),
)
def test_wraps_never_lose_or_invent_parts(bits, start, made):
    value = start % (1 << bits)
    samples = [Sample("m.good_total", 0.0, float(value))]
    for n, parts in enumerate(made, start=1):
        value = (value + parts) % (1 << bits)
        samples.append(Sample("m.good_total", 60.0 * n, float(value)))
    window = Interval(0.0, 60.0 * len(made))
    counter = decode_counter(Ledger(samples).series("m.good_total"), window, CYCLE)
    # Reading an exact wrap needs a counter that is not close to zero in 16 and 32 bits at once.
    assert counter.at(window.end) == sum(made)
    assert counter.uncertainty == 0


def test_restart_gives_a_range():
    found = step(40_000, 7)
    assert (found.low, found.high) == (7, 32)


@pytest.mark.parametrize(("before", "after"), [(5, 3_000_000_000), (3_000_000_000, 90_000)])
def test_a_counter_set_to_another_value_claims_no_parts(before, after):
    found = step(before, after)
    assert found.low == 0
    assert found.high == 32


def test_a_machine_faster_than_configured_is_not_a_broken_counter():
    found = step(1000, 1090)  # three times the ideal speed
    assert (found.low, found.high) == (90, 90)


@pytest.mark.parametrize(
    ("state", "activity"),
    [(6, Activity.RUN), (4, Activity.WAIT), (5, Activity.WAIT), (2, Activity.STOP)]
    + [(9, Activity.STOP), (11, Activity.STOP), (99, Activity.STOP)],
)
def test_packml_states(state, activity):
    assert activity_of(state) is activity


@given(
    st.lists(
        st.tuples(st.floats(-50, 1100), st.sampled_from([2, 5, 6, 9, 11]), st.integers(0, 3)),
        max_size=30,
        unique_by=lambda x: x[0],
    )
)
def test_timeline_covers_the_window_once(events):
    window = Interval(0.0, 1000.0)
    samples = [Sample("filler.state", t, float(s)) for t, s, _ in events]
    samples += [Sample("filler.fault_code", t, float(c)) for t, _, c in events]
    timeline = machine_timeline(Ledger(samples), LINE, 0, window)
    assert timeline[0].start == window.start
    assert timeline[-1].end == window.end
    assert all(a.end == b.start for a, b in zip(timeline, timeline[1:], strict=False))
    assert all(s.seconds > 0 for s in timeline)


def test_silence_is_not_running():
    samples = [Sample("filler.state", 0.0, 6.0)]
    samples += [Sample("filler.heartbeat", float(t), t / 5) for t in range(0, 101, 5)]
    samples += [Sample("filler.heartbeat", float(t), t / 5) for t in range(400, 501, 5)]
    timeline = machine_timeline(Ledger(samples), LINE, 0, Interval(0.0, 500.0))
    assert [(s.activity, s.start, s.end) for s in timeline] == [
        (Activity.RUN, 0.0, 100.0),
        (Activity.UNOBSERVED, 100.0, 400.0),
        (Activity.RUN, 400.0, 500.0),
    ]


def test_two_values_at_one_time_are_refused():
    with pytest.raises(ValueError, match="two different values"):
        Ledger([Sample("a", 1.0, 1.0), Sample("a", 1.0, 2.0)])
