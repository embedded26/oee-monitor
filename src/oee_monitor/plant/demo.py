"""Simulate a shift with four injected faults, store its signals through the API and explain it.

    API_URL=http://localhost:8004 API_KEY=... python -m oee_monitor.plant.demo

The shift ended a few minutes ago. The faults and their true cost, which is measured by running the
simulated line again without them, are printed next to what the service found.
"""

import os
import sys
import urllib.error
import urllib.parse
from datetime import UTC, datetime, timedelta

from oee_monitor.plant.client import Api
from oee_monitor.plant.faults import Breakdown, Fault, ScrapBurst, TelemetryGap, UtilityDrop
from oee_monitor.plant.line import MachineConfig, PlantConfig
from oee_monitor.plant.recorder import record, run

API_URL = os.environ.get("API_URL", "http://localhost:8004")
PUBLIC_URL = os.environ.get("PUBLIC_URL", API_URL)  # as seen from the browser
API_KEY = os.environ.get("API_KEY", "")
HOURS = 8
BATCH = 5000

PLANT = PlantConfig(
    machines=(
        MachineConfig("filler", 3.6, buffer_after=30),
        MachineConfig("capper", 3.5, buffer_after=20),
        MachineConfig("labeller", 4.0, buffer_after=20),
        MachineConfig("packer", 3.4),
    ),
    utilities={"air_pressure": 6.0},
    seed=7,
)
FAULTS: dict[str, Fault] = {
    "Loud, but mostly absorbed: filler stops for 6 min": Breakdown("filler", 4000, 360, 21),
    "Quiet: low air pressure slows filler and capper": UtilityDrop(
        "air_pressure", 9000, 14400, 4.4, ("filler", "capper"), 1.45
    ),
    "Hidden by it: labeller stops for 15 min": Breakdown("labeller", 13000, 900, 42),
    "Silent: capper rejects 15 % of its parts": ScrapBurst("capper", 18000, 23000, 0.15),
    "Harmless: no data for 10 min": TelemetryGap(25000, 600),
}


def main() -> int:
    api = Api(API_URL, API_KEY)
    end = datetime.now(UTC).replace(second=0, microsecond=0) - timedelta(minutes=5)
    start = end - timedelta(hours=HOURS)
    name = f"demo-{start:%Y%m%d-%H%M}"
    line = api.call("POST", "/lines", {"name": name, "description": "simulated shift"})
    for position, m in enumerate(PLANT.machines, start=1):
        machine = {
            "name": m.name,
            "ideal_cycle_time_s": m.cycle_s,
            "position": position,
            "buffer_after": m.buffer_after,
        }
        api.call("POST", f"/lines/{line['id']}/machines", machine)
    condition = {"signal": "air_pressure", "low": 5.0, "affects": ["filler", "capper", "packer"]}
    api.call("POST", f"/lines/{line['id']}/conditions", condition)

    recording = record(PLANT, list(FAULTS.values()), HOURS * 3600)
    rows = [
        {"signal": signal, "ts": (start + timedelta(seconds=t)).isoformat(), "value": value}
        for signal, t, value in recording.samples
    ]
    for i in range(0, len(rows), BATCH):
        api.call("POST", f"/lines/{line['id']}/samples", {"samples": rows[i : i + BATCH]})
    print(f"Stored {len(rows)} samples of line {name}.\n")

    period = {"start": start.isoformat(), "end": end.isoformat()}
    query = urllib.parse.urlencode(period)
    result = api.call("GET", f"/lines/{line['id']}/explanation?{query}")
    print(result["summary"], "\n\nFound:")
    for cause in result["causes"]:
        print(f"  {cause['parts']:6.0f} parts  {cause['description']}")
    print("\nInjected, with the parts gained by leaving out this fault alone:")
    for text, fault in FAULTS.items():
        others = [f for f in FAULTS.values() if f is not fault]
        gained = run(PLANT, others, HOURS * 3600).good_out - recording.good_out
        print(f"  {gained:6d} parts  {text}")
    print(f"\nOpen {PUBLIC_URL}/explain#{urllib.parse.urlencode({'line': line['id'], **period})}")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except urllib.error.URLError as exc:
        sys.exit(f"The service at {API_URL} did not accept the demo: {exc}")
