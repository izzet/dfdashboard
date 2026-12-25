"""Write bottleneck tables next to the first run, for the browser tests."""

import glob
import gzip
import json
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "../../../tests"))
from traces import write_table  # noqa: E402

run = sorted(d for d in glob.glob(os.path.join(sys.argv[1], "*")) if os.path.isdir(d))[0]
events = []
for path in glob.glob(os.path.join(run, "**", "*.pfw.gz"), recursive=True):
    with gzip.open(path, "rt") as fh:
        rows = (json.loads(line) for line in fh if line.startswith("{"))
        # Reads carry the host; metadata and the app span do not.
        reads = [r for r in rows if r.get("dur") and "hhash" in r["args"]]
        events += [(r["ts"], r["pid"], r["args"]["hhash"]) for r in reads]
start, end = min(events)[0], max(events)[0]
pid, host = min((pid, host) for _, pid, host in events)
step = (end - start) // 20

items = [
    {"title": "Reads wait", "pattern": "steady", "share": 0.62},
    {"title": "Checkpoints stall", "pattern": "bursts", "share": 0.05},
]
write_table(
    f"{run}/.dftracer/bottlenecks.pfw.gz",
    "bottlenecks",
    [
        {
            "id": i,
            "rank": i,
            "layer": "POSIX",
            "lost_us": step,
            "share_of": "the run",
            "why": "The first read is slow.",
            "suggestion": "Read ahead.",
            **item,
        }
        for i, item in enumerate(items, 1)
    ],
)
# One process loses exactly what the run loses, so both strips must look alike.
lost = {1: [0.6] * 18, 2: [0, 0, 0, 1, 0, 0, 0, 0, 0, 0, 0.8, 0.8]}
regions = [
    {
        "bottleneck": id,
        "start_us": start + i * step,
        "end_us": start + (i + 1) * step,
        "host": where[0],
        "pid": where[1],
        "lost_us": int(share * step),
    }
    for id, shares in lost.items()
    for i, share in enumerate(shares)
    for where in ((host, pid), (None, None))
    if share
]
write_table(f"{run}/.dftracer/regions.pfw.gz", "regions", regions)
