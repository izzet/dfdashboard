"""Add waits and a bottleneck table to the first run, for the browser tests."""

import glob
import gzip
import json
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "../../../tests"))
from traces import event, write_table, write_trace  # noqa: E402

run = sorted(d for d in glob.glob(os.path.join(sys.argv[1], "*")) if os.path.isdir(d))[0]
files = glob.glob(os.path.join(run, "**", "*.pfw.gz"), recursive=True)
events = []
for path in files:
    with gzip.open(path, "rt") as fh:
        rows = (json.loads(line) for line in fh if line.startswith("{"))
        # Reads carry the host; metadata and the app span do not.
        reads = [r for r in rows if r.get("dur") and "hhash" in r["args"]]
        events += [(r["ts"], r["pid"], r["args"]["hhash"]) for r in reads]
start, end = min(events)[0], max(events)[0]
pid, host = min((pid, host) for _, pid, host in events)
step = (end - start) // 20


def wait(name: str, first: int, steps: float) -> dict:
    # One process waits alone, so its strip must look exactly like the run's.
    at, dur = start + first * step, int(steps * step)
    return event(name, at, dur, cat="wait", pid=pid, tid=pid, hhash=host)


waits = [wait("wait", i, 0.6) for i in range(18)] + [wait("stall", 3, 1), wait("stall", 10, 2)]
# The dashboard reads the compact files of a finished run, and the raw ones of others.
for folder in {os.path.dirname(f) for f in files}:
    write_trace(folder, waits, "waits.pfw.gz")

common = {
    "layer": "fetch_data",
    "combine": "any",
    "processes": 1,
    "start_us": start,
    "end_us": end,
    "lost_us": step,
    "share_of": "the run",
    "cause": None,
    "why": "The first read is slow.",
    "suggestion": "Read ahead.",
}
bursts = {"filter": 'name == "stall"', "pattern": "bursts"}
rows = [
    {"title": "Reads wait", "filter": 'name == "wait"', "pattern": "steady", "share": 0.62},
    {"title": "Checkpoints stall", **bursts, "share": 0.05},
    {"title": "Not understood", **bursts, "pattern": "sometimes", "share": 0.04},
    *({"title": f"Small {i}", **bursts, "share": 0.02} for i in range(5)),
]
write_table(
    f"{run}/.dftracer/bottlenecks.pfw.gz",
    "bottlenecks",
    [{"id": i, "rank": i, **common, **row} for i, row in enumerate(rows, 1)],
)
