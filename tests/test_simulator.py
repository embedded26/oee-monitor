import random
from datetime import UTC, datetime, timedelta

import pytest

from oee_monitor.services.oee import compute_line_oee, compute_machine_oee
from oee_monitor.services.simulator import simulate_day


def test_simulate_day_produces_plausible_oee(db):
    rng = random.Random(7)
    day_start = datetime(2026, 11, 2, 0, 0, tzinfo=UTC)
    line = simulate_day(db, rng, day_start)
    day_end = day_start + timedelta(days=1)

    per_machine_oee = []
    for machine in line.machines:
        r = compute_machine_oee(db, machine, day_start, day_end)
        assert 0.0 <= r.availability <= 1.0
        assert 0.0 <= r.performance <= 1.0
        assert 0.0 <= r.quality <= 1.0
        assert 0.0 <= r.oee <= 1.0
        assert r.oee == pytest.approx(r.availability * r.performance * r.quality)
        assert r.total_count > 0
        per_machine_oee.append(r.oee)

    rollup = compute_line_oee(db, line.id, line.machines, day_start, day_end)
    assert 0.0 <= rollup.oee <= 1.0
    assert rollup.oee == pytest.approx(rollup.availability * rollup.performance * rollup.quality)
    # The line rollup OEE should sit within the span of its machines' OEEs.
    assert min(per_machine_oee) - 1e-9 <= rollup.oee <= max(per_machine_oee) + 1e-9
