import asyncio
import struct

import pytest

from oee_monitor.plant.faults import Breakdown, SlowRunning, UtilityDrop
from oee_monitor.plant.line import PlantLine
from oee_monitor.plant.live import PLANT as LIVE
from oee_monitor.plant.live import UTILITY_UNIT, answer, schedule, serve
from oee_monitor.plant.recorder import run
from oee_monitor.plant.scenarios import FAMILIES, scenario
from tests.explain.shifts import PLANT


def test_the_same_seed_gives_the_same_shift():
    fault = Breakdown("capper", 600, 300, 7)
    first, second = (run(PLANT, (fault,), 1800) for _ in range(2))
    assert first.good_out == second.good_out
    assert [first.registers(i) for i in range(4)] == [second.registers(i) for i in range(4)]


def test_no_part_is_lost_or_invented():
    line = run(PLANT, (SlowRunning("labeller", 300, 900, 1.5),), 3600)
    for i in range(3):
        before, after = line.machines[i], line.machines[i + 1]
        initial = round(PLANT.machines[i].buffer_after * PLANT.initial_fill)
        inside = after.remaining is not None or after.finished
        waiting = len(line.buffers[i])
        assert initial + before.good == after.good + after.reject + waiting + inside


def test_a_fault_never_adds_parts():
    normal = run(PLANT, (), 3600).good_out
    for fault in (Breakdown("filler", 600, 900, 1), Breakdown("packer", 600, 900, 1)):
        assert run(PLANT, (fault,), 3600).good_out <= normal


def test_a_drop_that_slows_nobody_costs_nothing():
    drop = UtilityDrop("air_pressure", 600, 3000, 4.4)
    assert run(PLANT, (drop,), 3600).good_out == run(PLANT, (), 3600).good_out


@pytest.mark.parametrize("family", FAMILIES)
def test_scenarios_are_reproducible(family):
    assert scenario(family, 5) == scenario(family, 5)
    assert scenario(family, 5) != scenario(family, 6)


@pytest.fixture
def live():
    line = PlantLine(LIVE, schedule(1))
    while line.now < 80:
        line.step()
    return line


def request(address, count, function=3):
    return struct.pack(">BHH", function, address, count)


def test_registers_of_a_stopped_machine(live):
    """The filler stops with code 21 after a minute."""
    response = answer(live, 1, request(0, 7))
    assert response[:2] == bytes([3, 14])
    state, code, good, reject, _ = struct.unpack(">HHIIH", response[2:])
    registers = live.registers(0)
    assert (code, good, reject) == (21, registers["good_total"], registers["reject_total"])
    assert state == registers["state"] != 6


def test_utilities(live):
    assert struct.unpack(">H", answer(live, UTILITY_UNIT, request(0, 1))[2:])[0] == 600


@pytest.mark.parametrize(
    ("unit", "pdu", "error"),
    [
        (1, request(0, 1, function=6), 1),  # writing is not supported
        (1, request(5, 9), 2),
        (1, request(0, 0), 3),
        (1, request(0, 126), 3),
        (1, b"\x03\x00", 3),
        (9, request(0, 1), 11),
    ],
)
def test_modbus_exceptions(live, unit, pdu, error):
    assert answer(live, unit, pdu) == bytes([pdu[0] | 0x80, error])


def test_modbus_over_tcp(live):
    async def talk():
        server = await asyncio.start_server(lambda r, w: serve(live, r, w), "127.0.0.1", 0)
        async with server:
            port = server.sockets[0].getsockname()[1]
            reader, writer = await asyncio.open_connection("127.0.0.1", port)
            for transaction in (7, 8):  # two requests on one connection
                pdu = request(1, 1)
                writer.write(struct.pack(">HHHB", transaction, 0, len(pdu) + 1, 1) + pdu)
                header = struct.unpack(">HHHB", await reader.readexactly(7))
                assert header == (transaction, 0, 5, 1)
                assert await reader.readexactly(4) == bytes([3, 2, 0, 21])
            writer.write(b"GET / HTTP/1.1\r\n\r\n")  # not Modbus: the connection is closed
            assert await reader.read() == b""
            writer.close()

    asyncio.run(asyncio.wait_for(talk(), 10))
