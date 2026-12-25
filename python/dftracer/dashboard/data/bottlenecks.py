"""The bottlenecks a diagnosis tool left next to a run, for the timeline.

A tool writes two dftracer-utils tables into ``<run folder>/.dftracer/``:
``bottlenecks.pfw.gz`` ranks what cost the run time, and ``regions.pfw.gz`` says
when and in which processes each one happened. They are optional extras, so
anything wrong with them is logged and reads as "no bottlenecks".
"""

from __future__ import annotations

import logging
import os
from typing import Any

from dftracer.utils.trace import TraceViewer
from pydantic import BaseModel, FiniteFloat

from ..trace import TraceData
from ..trace.index import _db_lock, _index_path_for
from .watch import _FORMAT_DIRS

log = logging.getLogger(__name__)

TABLE_DIR = ".dftracer"


class Region(BaseModel):
    """One occurrence. Times are microseconds from the start of the trace."""

    begin: int
    end: int
    lost_us: int  # summed over the processes, so it can exceed the elapsed time
    longest_us: int
    pids: list[int]


class Bottleneck(BaseModel):
    id: int
    rank: int
    title: str
    layer: str
    lost_us: int
    share: FiniteFloat  # 0..1
    why: str
    suggestion: str
    regions: list[Region]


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


def _read(trace: TraceData, folder: str) -> list[Bottleneck]:
    origin = trace.info().global_min_ts
    regions: dict[int, list[Region]] = {}
    for r in _rows(trace._index_dir, os.path.join(folder, "regions.pfw.gz")):
        region = Region(begin=r["start_us"] - origin, end=r["end_us"] - origin, **r)
        regions.setdefault(r["bottleneck"], []).append(region)
    found = [
        Bottleneck(regions=sorted(regions.get(r["id"], []), key=lambda x: x.begin), **r)
        for r in _rows(trace._index_dir, os.path.join(folder, "bottlenecks.pfw.gz"))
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
