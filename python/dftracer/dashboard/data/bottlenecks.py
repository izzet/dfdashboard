"""The bottlenecks a diagnosis tool left next to a run, for the timeline.

A tool writes one dftracer-utils table, ``<run folder>/.dftracer/bottlenecks.pfw.gz``.
It ranks what cost the run time and says which events are the waiting (``filter``).
When the time was lost is not in the table: it is the busy time of those events,
read from the trace at the resolution on screen.

The table is an optional extra. A row that cannot be used is logged and left
out, and a table that cannot be read is logged and reads as "no bottlenecks".
"""

from __future__ import annotations

import logging
import math
import os
from functools import lru_cache
from typing import Any, Literal, Optional

from dftracer.utils.index import Indexer
from dftracer.utils.trace import TraceViewer
from pydantic import BaseModel, Field, FiniteFloat, ValidationError

from ..trace import TraceData
from ..trace.index import _db_lock, _index_path_for
from ..trace.tree import _files_of, _set_index, _set_view
from .watch import _FORMAT_DIRS

log = logging.getLogger(__name__)

TABLE = os.path.join(".dftracer", "bottlenecks.pfw.gz")
MOMENTS = 5


class Window(BaseModel):
    """A stretch of the run. Times are microseconds from the start of the trace."""

    begin: int
    end: int
    lost: FiniteFloat  # 0..1 of this stretch, for the whole run


class ProcessId(BaseModel):
    host: str
    pid: int


class Row(BaseModel):
    """What the dashboard uses of one table row."""

    id: int
    rank: int
    title: str
    layer: str
    filter: str = Field(min_length=1)
    # "any": one waiting process holds up all of them. "mean": each process
    # loses only its own time.
    combine: Literal["any", "mean"]
    processes: int = Field(gt=0)
    start_us: int
    end_us: int
    lost_us: int
    share: FiniteFloat  # 0..1
    share_of: str
    pattern: Literal["steady", "bursts"]
    why: str
    suggestion: str


class Bottleneck(BaseModel):
    id: int
    rank: int
    title: str
    layer: str
    combine: Literal["any", "mean"]
    pattern: Literal["steady", "bursts"]
    lost_us: int
    share: FiniteFloat
    share_of: str
    why: str
    suggestion: str
    processes: list[ProcessId]  # the ones that ever wait
    worst: list[Window]


class BottlenecksPayload(BaseModel):
    bottlenecks: list[Bottleneck]


class RunStrip(BaseModel):
    id: int
    lost: list[float]  # 0..1 per bucket


class ProcessStrip(ProcessId):
    lost: list[float]


class StripsPayload(BaseModel):
    """Bucket ``i`` starts at ``first + i * bucket_us``; the first and the last
    one are cut to ``begin`` and ``end``."""

    begin: int
    end: int
    first: int
    bucket_us: int
    runs: list[RunStrip]
    picked: Optional[int]
    processes: list[ProcessStrip]  # of the picked bottleneck


def _run_folders(trace: TraceData) -> list[str]:
    """The folder of each run this trace covers."""
    out: dict[str, None] = {}
    for path in trace.paths:
        folder = path if os.path.isdir(path) else os.path.dirname(path)
        # A run keeps its table above the raw/ or compact/ folder of its files.
        # When only that folder was diagnosed, the table is inside: the newest counts.
        if os.path.basename(folder) in _FORMAT_DIRS:
            folder = max(os.path.dirname(folder), folder, key=_written)
        out[folder] = None
    return list(out)


def _written(folder: str) -> int:
    """When the table of a folder was written, or 0 when it has none."""
    try:
        return os.stat(os.path.join(folder, TABLE)).st_mtime_ns
    except OSError:
        return 0


def _table_rows(index_dir: str, path: str) -> list[dict[str, Any]]:
    # The engine would put its index next to the table, in the user's run folder.
    index = _index_path_for(index_dir, path)
    with _db_lock(index):
        cols = TraceViewer(path, index_dir=index or None).collect().to_dict()
    return [dict(zip(cols, row)) for row in zip(*cols.values())]


# Microseconds waited per bucket, by host hash and pid.
Lanes = dict[tuple[str, str], list[float]]


class _Grid:
    """The buckets that cover [lo, hi), the outer two cut to it."""

    def __init__(self, lo: int, hi: int, width: int, start: Optional[int] = None) -> None:
        self.lo, self.hi, self.width = lo, hi, width
        self.first = lo // width * width if start is None else start
        self.n = max(math.ceil((hi - self.first) / width), 1)

    def edges(self, i: int) -> tuple[int, int]:
        at = self.first + i * self.width
        return max(at, self.lo), min(at + self.width, self.hi)

    def put(self, lane: list[float], at: str, busy: Optional[float]) -> None:
        # A wait that ends where the window does also gives an empty bucket there.
        i = (int(at) - self.first) // self.width
        if busy and 0 <= i < self.n:
            lane[i] = busy

    def shares(self, busy: list[float], over: int = 1) -> list[float]:
        """Busy time as a part of each bucket, of ``over`` processes."""
        out = []
        for i, b in enumerate(busy):
            begin, end = self.edges(i)
            out.append(round(min(1.0, b / ((end - begin) * over)), 3))
        return out


def _ask(
    trace: TraceData,
    row: Row,
    lo: int,
    hi: int,
    metric: str,
    by_process: bool = False,
    grid: Optional[_Grid] = None,
) -> dict[str, list[Any]]:
    """A metric of the row's events in [lo, hi), over all files at once: whether
    any process waits cannot be added up from one file at a time."""
    with _db_lock(_set_index(trace)):
        view = _set_view(trace)
        if view is None:
            raise ValueError("the trace has no readable files")
        plan = view.filter(row.filter).time_range(lo, hi)
        if by_process:
            plan = plan.group_by("hhash", "pid")
        if grid:
            plan = plan.time_bucket(grid.width, grid.first)
        return plan.agg(metric).collect().to_dict()


def _process(trace: TraceData, hhash: Optional[str], pid: str) -> ProcessId:
    name = trace.hosts().get(hhash or "") or trace.info().hosts.get(int(pid))
    return ProcessId(host=name or "unknown", pid=int(pid))


def _process_busy(trace: TraceData, row: Row, grid: _Grid) -> Lanes:
    """Each process's own waiting."""
    got = _ask(trace, row, grid.lo, grid.hi, "busy", by_process=True, grid=grid)
    lanes: Lanes = {}
    # A result without rows has no columns either.
    names = ("hhash", "pid", "time_bucket", "busy")
    for hhash, pid, at, value in zip(*(got.get(n, ()) for n in names)):
        grid.put(lanes.setdefault((hhash, pid), [0.0] * grid.n), at, value)
    return lanes


def _run_lost(
    trace: TraceData, row: Row, grid: _Grid, lanes: Optional[Lanes] = None
) -> list[float]:
    """The part of each bucket the whole run lost."""
    if row.combine == "mean":
        lanes = _process_busy(trace, row, grid) if lanes is None else lanes
        total = [sum(col) for col in zip(*lanes.values())] or [0.0] * grid.n
        return grid.shares(total, row.processes)
    got = _ask(trace, row, grid.lo, grid.hi, "busy", grid=grid)
    busy = [0.0] * grid.n
    for at, value in zip(got.get("time_bucket", ()), got.get("busy", ())):
        grid.put(busy, at, value)
    return grid.shares(busy)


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


def _describe(trace: TraceData, row: Row) -> Bottleneck:
    """A row with what only the trace knows: who waits, and when it is worst."""
    origin = trace.info().global_min_ts
    got = _ask(trace, row, row.start_us, row.end_us, "count", by_process=True)
    waits = got.get("count", [])
    if not waits:
        log.warning("bottleneck %d: no event of the trace matches %s", row.id, row.filter)
    run = row.end_us - row.start_us
    width = run // 100
    if row.pattern == "steady" and waits:
        # A steady problem waits about once per step. Windows shorter than two
        # steps would rank single waits instead of bad stretches.
        width = max(width, 2 * run // max(waits))
    grid = _Grid(row.start_us, row.end_us, max(min(width, run // 10), 1), row.start_us)
    windows = [
        Window(begin=grid.edges(i)[0] - origin, end=grid.edges(i)[1] - origin, lost=lost)
        for i, lost in enumerate(_run_lost(trace, row, grid))
    ]
    # What is left over at the end can be too short to compare with the rest.
    if len(windows) > 1 and windows[-1].end - windows[-1].begin < grid.width / 2:
        windows.pop()
    return Bottleneck(
        **row.model_dump(exclude={"processes"}),
        processes=[
            _process(trace, hhash, pid)
            for hhash, pid in zip(got.get("hhash", ()), got.get("pid", ()))
        ],
        worst=worst_moments(windows),
    )


def _build_index(trace: TraceData) -> None:
    """Index all files together, in full, before the first question.

    A query builds only what it needs. When the first one has a time range,
    dftracer-utils up to 0.1.2 keeps an index that makes every later query
    several times slower.
    """
    with _db_lock(_set_index(trace)):
        Indexer(_files_of(trace), index_dir=_set_index(trace)).ensure()
        trace._setview = None  # opened on the index as it was


def _why_not(exc: Exception) -> str:
    if isinstance(exc, ValidationError):
        return "; ".join(f"{'.'.join(map(str, e['loc']))}: {e['msg']}" for e in exc.errors())
    return f"{type(exc).__name__}: {exc}"


# A pan asks for strips many times a second, so the table and the worst moments
# are read once per table file. ``stamp`` is what makes a rewritten one new.
@lru_cache(maxsize=16)
def _read(trace: TraceData, path: str, stamp: tuple[int, int]) -> list[tuple[Row, Bottleneck]]:
    found: dict[int, tuple[Row, Bottleneck]] = {}
    _build_index(trace)
    for i, raw in enumerate(_table_rows(trace.index_dir, path)):
        try:
            row = Row(**raw)
            if row.end_us <= row.start_us:
                raise ValueError("end_us is not after start_us")
            if row.id in found:
                raise ValueError(f"id {row.id} is used twice")
            found[row.id] = (row, _describe(trace, row))
        except Exception as exc:
            log.warning("leaving out row %d of %s: %s", i, path, _why_not(exc))
    return sorted(found.values(), key=lambda f: f[0].rank)


def _found(trace: TraceData) -> list[tuple[Row, Bottleneck]]:
    folders = _run_folders(trace)
    if len(folders) != 1:
        # Ranks and shares are about one run, so a union of runs shows none.
        log.info("bottlenecks are per run and %d are open; pick one with ?run=", len(folders))
        return []
    path = os.path.join(folders[0], TABLE)
    try:
        stat = os.stat(path)
    except OSError:
        log.info("no bottleneck table at %s", path)
        return []
    try:
        return _read(trace, path, (stat.st_mtime_ns, stat.st_size))
    except Exception as exc:
        log.warning("cannot use the bottleneck table %s: %s", path, _why_not(exc))
        return []


def bottlenecks(trace: TraceData) -> BottlenecksPayload:
    """The ranked bottlenecks of the run, or none when it has no usable table."""
    return BottlenecksPayload(bottlenecks=[b for _, b in _found(trace)])


def strips(
    trace: TraceData, begin: float, end: float, buckets: int, picked: Optional[int] = None
) -> StripsPayload:
    """How much of each bucket was lost, by the run and by each process.

    The run's share is asked for every bottleneck, the processes' only for the
    picked one: only its strips are on screen.
    """
    if not end > begin:
        raise ValueError("end must be after begin")
    origin = trace.info().global_min_ts
    lo, hi = origin + math.floor(begin), origin + math.ceil(end)
    grid = _Grid(lo, hi, max(math.ceil((hi - lo) / buckets), 1))
    runs: list[RunStrip] = []
    processes: list[ProcessStrip] = []
    for row, _ in _found(trace):
        lanes = _process_busy(trace, row, grid) if row.id == picked else None
        runs.append(RunStrip(id=row.id, lost=_run_lost(trace, row, grid, lanes)))
        for (hhash, pid), busy in (lanes or {}).items():
            who = _process(trace, hhash, pid)
            processes.append(ProcessStrip(host=who.host, pid=who.pid, lost=grid.shares(busy)))
    return StripsPayload(
        begin=lo - origin,
        end=hi - origin,
        first=grid.first - origin,
        bucket_us=grid.width,
        runs=runs,
        picked=picked,
        processes=processes,
    )
