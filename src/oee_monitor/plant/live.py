"""The simulated line in real time, readable over Modbus TCP like a row of real PLCs.

    python -m oee_monitor.plant.live

Machine ``i`` answers as unit ``i``, counted from 1, and the utilities as unit 100. All values are
holding registers with the high word first:

    machine:   0 state, 1 fault code, 2-3 good parts, 4-5 rejected parts, 6 heartbeat
    utilities: 0 air pressure in 0.01 bar

Only function 3 (read holding registers) is served, which is all the gateway uses.
"""

from __future__ import annotations

import asyncio
import logging
import os
import struct
import time

from oee_monitor.plant.faults import Breakdown, Fault, MicroStops, ScrapBurst, UtilityDrop
from oee_monitor.plant.line import MachineConfig, PlantConfig, PlantLine

log = logging.getLogger("oee_monitor.plant.live")

PORT = 5020
UTILITY_UNIT = 100
ROUND_S = 900  # the faults repeat every 15 minutes

PLANT = PlantConfig(
    machines=(
        MachineConfig("filler", 1.8, buffer_after=20, scrap=0.004),
        MachineConfig("capper", 1.75, buffer_after=12, scrap=0.004),
        MachineConfig("labeller", 2.0, buffer_after=12, scrap=0.004),
        MachineConfig("packer", 1.7, scrap=0.004),
    ),
    utilities={"air_pressure": 6.0},
    seed=11,
)


def schedule(rounds: int) -> list[Fault]:
    """Each round has a loud stop, a quiet drop in air pressure, jams and scrap."""
    faults: list[Fault] = []
    for n in range(rounds):
        t = n * ROUND_S
        faults += [
            Breakdown("filler", t + 60, 45, 21),
            UtilityDrop("air_pressure", t + 180, t + 400, 4.4, ("filler", "capper"), 1.6),
            MicroStops("packer", t + 450, t + 600, 40, 12, 33),
            ScrapBurst("capper", t + 620, t + 800, 0.25),
        ]
    return faults


def register_image(line: PlantLine, unit: int) -> list[int] | None:
    if unit == UTILITY_UNIT:
        return [round(100 * line.utility("air_pressure"))]
    if not 1 <= unit <= len(line.machines):
        return None
    r = line.registers(unit - 1)
    good, reject = int(r["good_total"]), int(r["reject_total"])
    return [
        int(r["state"]),
        int(r["fault_code"]),
        *struct.unpack(">HH", struct.pack(">I", good)),
        *struct.unpack(">HH", struct.pack(">I", reject)),
        int(r["heartbeat"]),
    ]


def answer(line: PlantLine, unit: int, pdu: bytes) -> bytes:
    """Protocol data unit of the response, or a Modbus exception."""
    function = pdu[0]
    if function != 3:
        return bytes([function | 0x80, 1])  # illegal function
    if len(pdu) != 5:
        return bytes([function | 0x80, 3])  # illegal data value
    address, count = struct.unpack(">HH", pdu[1:5])
    image = register_image(line, unit)
    if image is None:
        return bytes([function | 0x80, 11])  # gateway target device failed to respond
    if not 1 <= count <= 125:
        return bytes([function | 0x80, 3])
    if address + count > len(image):
        return bytes([function | 0x80, 2])  # illegal data address
    return bytes([function, 2 * count]) + struct.pack(
        f">{count}H", *image[address : address + count]
    )


async def serve(
    line: PlantLine, reader: asyncio.StreamReader, writer: asyncio.StreamWriter
) -> None:
    try:
        while True:
            header = await reader.readexactly(7)
            transaction, protocol, length, unit = struct.unpack(">HHHB", header)
            if protocol != 0 or not 2 <= length <= 254:
                return
            response = answer(line, unit, await reader.readexactly(length - 1))
            header = struct.pack(">HHHB", transaction, 0, len(response) + 1, unit)
            writer.write(header + response)
            await writer.drain()
    except (asyncio.IncompleteReadError, ConnectionError):
        pass  # the client went away
    finally:
        writer.close()


async def advance(line: PlantLine) -> None:
    """Keep the simulation level with the clock."""
    start = time.monotonic()
    while True:
        while line.now < time.monotonic() - start:
            line.step()
        await asyncio.sleep(line.dt / 2)


async def main() -> None:
    logging.basicConfig(level=logging.INFO)
    line = PlantLine(PLANT, schedule(rounds=96))
    port = int(os.environ.get("PLANT_PORT", PORT))
    server = await asyncio.start_server(lambda r, w: serve(line, r, w), "0.0.0.0", port)  # noqa: S104
    log.info("simulated line listens on port %s", port)
    async with server:
        await advance(line)


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        pass
