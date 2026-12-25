"""The bottlenecks a diagnosis tool left next to a run, for the timeline.

A tool writes two dftracer-utils tables into ``<run folder>/.dftracer/``:
``bottlenecks.pfw.gz`` ranks what cost the run time, and ``regions.pfw.gz`` says
how much of each time window was lost, by the whole run and by each process.
They are optional extras, so anything wrong with them is logged and reads as
"no bottlenecks".
"""

from __future__ import annotations

import logging
import os
from typing import Any, Literal

from dftracer.utils.trace import TraceViewer
from pydantic import BaseModel, FiniteFloat

from ..trace import TraceData
from ..trace.index import _db_lock, _index_path_for
from .watch import _FORMAT_DIRS

log = logging.getLogger(__name__)

TABLE_DIR = ".dftracer"


MOMENTS = 5


class Window(BaseModel):
    """A stretch of the run. Times are microseconds from the start of the trace."""

    begin: int
    end: int
    lost: FiniteFloat  # 0..1 of this stretch, for the whole run


class Process(BaseModel):
    host: str
    pid: int
    lost: list[FiniteFloat]  # 0..1 per window of the bottleneck


class Bottleneck(BaseModel):
    id: int
    rank: int
    title: str
    layer: str
    pattern: Literal["steady", "bursts"]
    lost_us: int
    share: FiniteFloat  # 0..1
    share_of: str
    why: str
    suggestion: str
    windows: list[Window]
    processes: list[Process]
    worst: list[Window]


class BottlenecksPayload(BaseModel):
    bottlenecks: list[Bottleneck]


def _table_dirs(trace: TraceData) -> list[str]:
    """Where each run this trace covers would keep its tables."""
    out: dict[str, None] = {}
    for path in trace._paths:
        folder = path if os.path.isdir(path) else os.path.dirname(path)
        # A run keeps its tables above the raw/ or compact/ folder of its files.
        if os.path.basename(folder) in _FORMAT_DIRS and not os.path.isdir(
            os.path.join(folder, TABLE_DIR)
        ):
            folder = os.path.dirname(folder)
        out[os.path.join(folder, TABLE_DIR)] = None
    return list(out)


def _rows(index_dir: str, path: str) -> list[dict[str, Any]]:
    # The engine would put its index next to the table, in the user's run folder.
    index = _index_path_for(index_dir, path)
    with _db_lock(index):
        cols = TraceViewer(path, index_dir=index or None).collect().to_dict()
    return [dict(zip(cols, row)) for row in zip(*cols.values())]


def worst_moments(windows: list[Window]) -> list[Window]:
    """The stretches where this bottleneck is clearly worse than usual.

    Neighboring windows form one moment while they stay above the middle of
    the average and the peak. Half the peak would do for bursts, but it turns
    a steady problem into one moment as long as the run.
    """
    if not windows:
        return []
    span = windows[-1].end - windows[0].begin
    usual = sum(w.lost * (w.end - w.begin) for w in windows) / span
    level = (usual + max(w.lost for w in windows)) / 2
    moments: list[Window] = []
    for w in windows:
        if w.lost <= 0 or w.lost < level:
            continue
        last = moments[-1] if moments else None
        if last and last.end == w.begin:
            lost = last.lost * (last.end - last.begin) + w.lost * (w.end - w.begin)
            last.end = w.end
            last.lost = lost / (last.end - last.begin)
        else:
            moments.append(w.model_copy())
    return sorted(moments, key=lambda m: (-round(m.lost, 2), m.begin))[:MOMENTS]


def _spread(rows: list[dict[str, Any]], origin: int) -> dict[str, Any]:
    """The rows of one bottleneck as windows, and each process's loss in them."""
    spans = sorted({(r["start_us"], r["end_us"]) for r in rows})
    at = {span: i for i, span in enumerate(spans)}
    # A row without a process is the whole run. It is not the average of the
    # processes: when they wait for each other, the slowest one holds up all.
    run = [0.0] * len(spans)
    processes: dict[tuple[str, int], list[float]] = {}
    for r in rows:
        start, end = r["start_us"], r["end_us"]
        lost = min(1.0, r["lost_us"] / (end - start))
        if r["pid"] is None:
            run[at[start, end]] = lost
        else:
            lane = processes.setdefault((r["host"], r["pid"]), [0.0] * len(spans))
            lane[at[start, end]] = round(lost, 4)
    if all(r["pid"] is not None for r in rows):
        raise ValueError("a bottleneck has no rows for the whole run")
    windows = [
        Window(begin=start - origin, end=end - origin, lost=round(run[i], 4))
        for i, (start, end) in enumerate(spans)
    ]
    return {
        "windows": windows,
        "processes": [Process(host=h, pid=p, lost=v) for (h, p), v in processes.items()],
        "worst": worst_moments(windows),
    }


def _read(trace: TraceData, folder: str) -> list[Bottleneck]:
    regions: dict[int, list[dict[str, Any]]] = {}
    for r in _rows(trace._index_dir, os.path.join(folder, "regions.pfw.gz")):
        regions.setdefault(r["bottleneck"], []).append(r)
    origin = trace.info().global_min_ts
    found = [
        Bottleneck(**b, **_spread(regions.get(b["id"], []), origin))
        for b in _rows(trace._index_dir, os.path.join(folder, "bottlenecks.pfw.gz"))
    ]
    return sorted(found, key=lambda b: b.rank)


def bottlenecks(trace: TraceData) -> BottlenecksPayload:
    """The ranked bottlenecks of the run, or none when it has no usable tables."""
    none = BottlenecksPayload(bottlenecks=[])
    folders = _table_dirs(trace)
    if len(folders) != 1:
        # Ranks and shares are about one run, so a union of runs shows none.
        log.info("bottlenecks are per run and %d are open; pick one with ?run=", len(folders))
        return none
    if not os.path.isdir(folders[0]):
        log.info("no bottleneck tables in %s", folders[0])
        return none
    try:
        return BottlenecksPayload(bottlenecks=_read(trace, folders[0]))
    except Exception as exc:
        log.warning(
            "cannot use the bottleneck tables in %s: %s: %s", folders[0], type(exc).__name__, exc
        )
        return none
