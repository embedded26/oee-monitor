"""Registers the live simulated line in the telemetry gateway and in this service.

    API_URL=... API_KEY=... GATEWAY_URL=... GATEWAY_API_KEY=... PLANT_HOST=... \\
        python -m oee_monitor.plant.setup_factory

It can be run again at any time. What exists already is left alone.
"""

from __future__ import annotations

import os
import sys
import urllib.error
from typing import Any

from oee_monitor.plant.client import Api
from oee_monitor.plant.live import PLANT, PORT, UTILITY_UNIT

LINE = "live-line"
# Values are stored when they change. The heartbeat changes every few seconds, so a silent machine
# can be told apart from one whose values stay the same.
ON_CHANGE = 0.5
MACHINE_TAGS: tuple[dict[str, Any], ...] = (
    {"name": "state", "address": 0, "data_type": "uint16", "deadband": ON_CHANGE},
    {"name": "fault_code", "address": 1, "data_type": "uint16", "deadband": ON_CHANGE},
    {"name": "good_total", "address": 2, "data_type": "uint32", "deadband": ON_CHANGE},
    {"name": "reject_total", "address": 4, "data_type": "uint32", "deadband": ON_CHANGE},
    {"name": "heartbeat", "address": 6, "data_type": "uint16", "deadband": ON_CHANGE},
)
AIR_TAG = {"name": "air_pressure", "address": 0, "scale": 0.01, "unit": "bar", "deadband": 0.05}


def ensure(api: Api, path: str, body: dict[str, Any]) -> dict[str, Any]:
    """Create the item, or return the one that already has this name."""
    try:
        return api.call("POST", path, body)
    except urllib.error.HTTPError as exc:
        if exc.code != 409:
            raise
    key = "name" if "name" in body else "signal"
    return next(item for item in api.call("GET", path) if item[key] == body[key])


def main() -> int:
    service = Api(os.environ["API_URL"], os.environ["API_KEY"])
    gateway = Api(os.environ["GATEWAY_URL"], os.environ["GATEWAY_API_KEY"])
    plc = {"host": os.environ.get("PLANT_HOST", "plant"), "port": PORT}

    line = ensure(service, "/lines", {"name": LINE, "description": "simulated line, live"})
    for position, m in enumerate(PLANT.machines, start=1):
        machine = {
            "name": m.name,
            "ideal_cycle_time_s": m.cycle_s,
            "position": position,
            "buffer_after": m.buffer_after,
        }
        ensure(service, f"/lines/{line['id']}/machines", machine)
    condition = {"signal": "air_pressure", "low": 5.0, "affects": ["filler", "capper", "packer"]}
    ensure(service, f"/lines/{line['id']}/conditions", condition)

    for position, m in enumerate(PLANT.machines, start=1):
        device = ensure(
            gateway, "/api/v1/devices", {"name": f"{LINE}.{m.name}", "unit_id": position, **plc}
        )
        for tag in MACHINE_TAGS:
            ensure(gateway, f"/api/v1/devices/{device['id']}/tags", tag)
    utilities = {"name": f"{LINE}.utilities", "unit_id": UTILITY_UNIT, **plc}
    device = ensure(gateway, "/api/v1/devices", utilities)
    ensure(gateway, f"/api/v1/devices/{device['id']}/tags", AIR_TAG)
    print(f"Line {LINE} has id {line['id']}.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
