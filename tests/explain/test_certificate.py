import ast
import copy
import json
from pathlib import Path

import pytest

import oee_monitor
from oee_monitor.explain.certificate import build_certificate, input_samples
from oee_monitor.explain.engine import explain
from oee_monitor.explain.model import Interval
from oee_monitor.explain.verify import main, verify
from oee_monitor.plant.faults import Breakdown, CounterReset, UtilityDrop
from tests.explain.shifts import LINE, explained

FAULTS = (
    Breakdown("labeller", 2000, 900, 42),
    UtilityDrop("air_pressure", 3500, 6500, 4.4, ("filler", "capper"), 1.6),
    CounterReset("packer", 5000),
)
SOURCE = Path(oee_monitor.__file__).parent


@pytest.fixture(scope="module")
def result():
    return explained(*FAULTS)


@pytest.fixture(scope="module")
def certificate(result):
    return json.loads(json.dumps(build_certificate(result)))


@pytest.fixture(scope="module")
def samples(result):
    used = input_samples(LINE, result.shift.ledger, result.shift.window)
    return [tuple(s) for s in used]


def test_an_honest_certificate_holds(certificate, samples):
    assert verify(certificate) == []
    assert verify(certificate, samples) == []


def test_good_parts_follow_from_the_cited_samples_alone(result, certificate):
    """The few cited readings of the final counter give the same output as all samples."""
    cited = [s for s in result.shift.ledger if list(s) in certificate["evidence"]]
    again = explain(LINE, cited, Interval(*certificate["window"]))
    assert len(cited) < 0.02 * certificate["input"]["samples"]
    assert again.good_parts == result.good_parts
    assert again.oee == result.oee


def _set(path, value):
    def change(c):
        target = c
        for key in path[:-1]:
            target = target[key]
        target[path[-1]] = value(target[path[-1]]) if callable(value) else value

    return change


@pytest.mark.parametrize(
    "change",
    [
        _set(["result", "oee"], lambda v: v + 0.01),
        _set(["result", "good_parts"], lambda v: v + 1),
        _set(["result", "ideal_parts"], lambda v: v - 10),
        _set(["causes", 0, "parts"], lambda v: v / 2),
        _set(["account", "model_error"], 0.0),
        _set(["outcomes", "parts", 1], lambda v: v + 5),
        _set(["causes", 0, "episodes", 0, "end"], 1e9),
        _set(["output", 0, "readings"], []),
        _set(["evidence"], []),
        _set(["planned"], [[0, 60]]),
    ],
)
def test_a_changed_claim_is_found(certificate, change):
    forged = copy.deepcopy(certificate)
    change(forged)
    assert verify(forged)


def test_a_stop_needs_a_reading_that_shows_it(certificate):
    forged = copy.deepcopy(certificate)
    stop = next(c for c in forged["causes"] if c["kind"] == "stop")
    stop["code"] = 43
    for number in stop["episodes"][0]["evidence"]:
        forged["evidence"][number][2] = 6 if ".state" in forged["evidence"][number][0] else 0
    assert any("do not show a stop" in p for p in verify(forged))


def test_changed_missing_and_added_samples_are_found(certificate, samples):
    middle = len(samples) // 2
    signal, ts, value = samples[middle]
    assert verify(certificate, samples[:middle] + samples[middle + 1 :])
    assert verify(certificate, [*samples[:middle], (signal, ts, value + 1), *samples[middle + 1 :]])
    assert verify(certificate, [*samples, (signal, ts + 0.001, value)])


def test_command_line(tmp_path, certificate, samples, capsys):
    file, csv = tmp_path / "c.json", tmp_path / "s.csv"
    file.write_text(json.dumps(certificate))
    csv.write_text("signal,ts,value\n" + "".join(f"{s},{t:.6f},{v!r}\n" for s, t, v in samples))
    assert main([str(file), str(csv)]) == 0
    csv.write_text("\n".join(csv.read_text().splitlines()[:-1]))
    assert main([str(file), str(csv)]) == 1
    assert "FAIL" in capsys.readouterr().out
    assert main([]) == 2


def _imports(file: Path) -> set[str]:
    found = set()
    for node in ast.walk(ast.parse(file.read_text())):
        if isinstance(node, ast.Import):
            found |= {a.name for a in node.names}
        elif isinstance(node, ast.ImportFrom):
            found.add(node.module or "")
    return found


def test_the_verifier_shares_no_code_with_the_engine():
    names = _imports(SOURCE / "explain" / "verify.py")
    assert not {n for n in names if n.startswith(("oee_monitor", "numpy"))}


def test_plant_and_engine_do_not_know_each_other():
    """The plant judges the engine, so neither may use the other's model of a line."""
    for file in (SOURCE / "plant").glob("*.py"):
        assert not {n for n in _imports(file) if n.startswith("oee_monitor.explain")}, file.name
    for file in (SOURCE / "explain").glob("*.py"):
        assert not {n for n in _imports(file) if n.startswith("oee_monitor.plant")}, file.name
