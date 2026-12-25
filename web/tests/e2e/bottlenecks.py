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
        events += [(r["ts"], r["pid"]) for r in rows if r.get("ts") and "dur" in r]
start, end = min(events)[0], max(events)[0]
pids = [min(pid for _, pid in events)]  # one of two, so the other lane dims
step = (end - start) // 10

item = {"id": 1, "rank": 1, "title": "Reads wait", "layer": "POSIX", "lost_us": 2 * step}
item |= {"share": 0.2, "why": "The first read is slow.", "suggestion": "Read ahead."}
write_table(f"{run}/.dftracer/bottlenecks.pfw.gz", "bottlenecks", [item])
regions = [
    {
        "bottleneck": 1,
        "start_us": at,
        "end_us": at + step,
        "lost_us": step,
        "longest_us": step,
        "pids": pids,
    }
    for at in (start + step, start + 5 * step)
]
write_table(f"{run}/.dftracer/regions.pfw.gz", "regions", regions)
