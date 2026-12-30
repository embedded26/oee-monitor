"""Register a demo line, machines, shift calendar and threshold rules through
the REST API.

Usage: API_URL=http://localhost:8004 API_KEY=... python3 scripts/seed_demo.py
Only uses the Python standard library so it runs anywhere.
"""

import json
import os
import sys
import urllib.error
import urllib.request

API_URL = os.environ.get("API_URL", "http://localhost:8004")
API_KEY = os.environ.get("API_KEY", "")

LINE = {"name": "demo-line-1", "description": "Seeded demo stamping & welding line"}
MACHINES = [
    {"name": "press-1", "ideal_cycle_time_s": 4.0},
    {"name": "press-2", "ideal_cycle_time_s": 4.5},
    {"name": "welder-1", "ideal_cycle_time_s": 6.0},
]
SHIFTS = [
    {
        "name": "Shift A",
        "weekdays": "0,1,2,3,4,5,6",
        "start_time": "06:00:00",
        "end_time": "14:00:00",
    },
    {
        "name": "Shift B",
        "weekdays": "0,1,2,3,4,5,6",
        "start_time": "14:00:00",
        "end_time": "22:00:00",
    },
    {
        "name": "Shift C",
        "weekdays": "0,1,2,3,4,5,6",
        "start_time": "22:00:00",
        "end_time": "06:00:00",
    },
]
BREAKS = [
    {
        "kind": "break",
        "label": "Shift A meal break",
        "recurrence": "daily",
        "weekdays": "0,1,2,3,4,5,6",
        "start_time": "10:00:00",
        "end_time": "10:30:00",
    },
    {
        "kind": "break",
        "label": "Shift B meal break",
        "recurrence": "daily",
        "weekdays": "0,1,2,3,4,5,6",
        "start_time": "18:00:00",
        "end_time": "18:30:00",
    },
    {
        "kind": "break",
        "label": "Shift C meal break",
        "recurrence": "daily",
        "weekdays": "0,1,2,3,4,5,6",
        "start_time": "02:00:00",
        "end_time": "02:30:00",
    },
]
PRODUCT = {"code": "WIDGET-100", "name": "Widget 100", "ideal_cycle_time_s": 4.0}


def call(method: str, path: str, body: dict | None = None) -> dict:
    req = urllib.request.Request(
        API_URL + path,
        method=method,
        data=json.dumps(body).encode() if body else None,
        headers={"Content-Type": "application/json", "X-API-Key": API_KEY},
    )
    with urllib.request.urlopen(req, timeout=10) as resp:
        return json.loads(resp.read() or b"{}")


def get_or_create(method_path: str, body: dict, list_path: str, match_key: str) -> dict:
    try:
        return call("POST", method_path, body)
    except urllib.error.HTTPError as exc:
        if exc.code != 409:
            raise
        existing = next(x for x in call("GET", list_path) if x[match_key] == body[match_key])
        print(f"{list_path}: '{body[match_key]}' already exists, reusing id {existing['id']}")
        return existing


def main() -> int:
    line = get_or_create("/lines", LINE, "/lines", "name")
    line_id = line["id"]

    for machine in MACHINES:
        get_or_create(f"/lines/{line_id}/machines", machine, f"/lines/{line_id}/machines", "name")

    get_or_create("/products", PRODUCT, "/products", "code")

    existing_shifts = {s["name"] for s in call("GET", f"/lines/{line_id}/shift-patterns")}
    for shift in SHIFTS:
        if shift["name"] in existing_shifts:
            print("shift pattern already exists:", shift["name"])
            continue
        call("POST", f"/lines/{line_id}/shift-patterns", shift)
        print("created shift pattern", shift["name"])

    existing_windows = {w["label"] for w in call("GET", f"/lines/{line_id}/planned-windows")}
    for window in BREAKS:
        if window["label"] in existing_windows:
            print("planned window already exists:", window["label"])
            continue
        call("POST", f"/lines/{line_id}/planned-windows", window)
        print("created planned window", window["label"])

    machines = call("GET", f"/lines/{line_id}/machines")
    for m in machines:
        rule = {"machine_id": m["id"], "metric": "oee", "threshold": 0.60, "window_hours": 8.0}
        try:
            call("POST", "/threshold-rules", rule)
            print("created threshold rule for", m["name"])
        except urllib.error.HTTPError as exc:
            if exc.code != 409:
                raise

    print(f"\nSeed complete. Line id={line_id}. Try:")
    print(f"  curl -H \"X-API-Key: $API_KEY\" '{API_URL}/lines/{line_id}/machines'")
    return 0


if __name__ == "__main__":
    sys.exit(main())
