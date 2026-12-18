"""What each run measured, kept per device, so a build can be compared with the one before it.

One JSON line per run in results/<device>/history.jsonl. A reading only means
something beside one taken at a similar uptime: memory settles over hours, so
a fresh boot is compared with the previous image's fresh boot, not its tenth day.
"""

import json
import re
import time
from pathlib import Path

RESULTS = Path(__file__).resolve().parent.parent / "results"


def path_for(target):
    return RESULTS / re.sub(r"[^\w.@-]", "_", target) / "history.jsonl"


def load(path):
    if not path.exists():
        return []
    records = []
    for line in path.read_text().splitlines():
        try:
            records.append(json.loads(line))
        except json.JSONDecodeError:
            continue
    return records


def append(path, record):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a") as f:
        f.write(json.dumps(record, sort_keys=True) + "\n")


def similar_uptime(a, b):
    """Within a quarter of each other, or ten minutes when both are short;
    past a day memory has settled and any two compare."""
    if a >= 86400 and b >= 86400:
        return True
    return abs(a - b) <= max(600, 0.25 * max(a, b))


def previous_image(records, current):
    """The latest record of another image taken at an uptime like `current`'s, or None."""
    for record in reversed(records):
        if record.get("image") != current["image"] and similar_uptime(record["uptime_s"], current["uptime_s"]):
            return record
    return None


def snapshot(device):
    record = {"at": int(time.time()), "image": device.image, "uptime_s": device.uptime_s(),
              "memory_kb": device.kernel_memory_kb()}
    if device.uplink:
        record["uplink"] = device.uplink_station()
    return record
