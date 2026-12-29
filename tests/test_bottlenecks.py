"""The bottleneck table next to a run, and the strips read from its trace."""

import logging
import os

import pytest
from traces import posix, write_table, write_trace  # noqa: E402

pytest.importorskip("dftracer.utils")

from dftracer.dashboard.config import Settings  # noqa: E402
from dftracer.dashboard.data.bottlenecks import Window, worst_moments  # noqa: E402
from dftracer.dashboard.server import create_app  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

START = 1_000_000  # where the trace begins
RUN = 1000  # how long the run is
HASH = "abc123"

# Who waits when. Process 2 waits across the start of process 1's second wait.
WAITS = {1: [(100, 100), (500, 200)], 2: [(400, 200)]}


def _wait(pid: int, at: int, dur: int, name: str = "wait") -> dict:
    return posix(1, pid=pid, start=START + at, dur=dur, name=name, hhash=HASH)[0]


def _row(id: int = 1, rank: int = 1, **changes) -> dict:
    row = {
        "id": id,
        "rank": rank,
        "title": f"problem {id}",
        "layer": "fetch_data",
        "filter": 'name == "wait"',
        "combine": "any",
        "processes": 2,
        "start_us": START,
        "end_us": START + RUN,
        "lost_us": 400,
        "share": 0.4,
        "share_of": "the run",
        "pattern": "bursts",
        "cause": None,
        "slope": None,
        "why": "because",
        "suggestion": "do this",
    }
    return {**row, **changes}


def _table(run, *rows: dict) -> None:
    write_table(run / ".dftracer" / "bottlenecks.pfw.gz", "bottlenecks", list(rows) or [_row()])


@pytest.fixture
def run(tmp_path):
    """Two processes on one host, each with its own trace file."""
    folder = tmp_path / "run"
    folder.mkdir()
    host = {"name": "HH", "ph": "M", "pid": 1, "tid": 1, "ts": START}
    host |= {"cat": "dftracer", "args": {"name": "n1", "value": HASH}}
    for pid, waits in WAITS.items():
        events = [_wait(pid, 0, RUN, name="app"), *(_wait(pid, *w) for w in waits)]
        write_trace(folder, [host, *events], f"p{pid}.pfw.gz")
    return folder


@pytest.fixture
def client(run, tmp_path):
    settings = Settings(trace_paths=[str(run)], index_dir=str(tmp_path / "idx"))
    with TestClient(create_app(settings)) as c:
        yield c


def _items(client, **params) -> list[dict]:
    r = client.get("/api/viz/bottlenecks", params=params)
    assert r.status_code == 200
    return r.json()["bottlenecks"]


def _strips(client, begin=0, end=RUN, **params) -> dict:
    r = client.get(
        "/api/viz/bottlenecks/strips", params={"begin": begin, "end": end, "buckets": 10, **params}
    )
    assert r.status_code == 200
    return r.json()


def test_items_are_ranked_and_name_the_processes_that_wait(run, client):
    _table(run, _row(7, 2), _row(3, 1))
    items = _items(client)
    assert [(b["id"], b["rank"]) for b in items] == [(3, 1), (7, 2)]
    who = sorted((p["host"], p["pid"]) for p in items[0]["processes"])
    assert who == [("n1", 1), ("n1", 2)]


def test_one_waiting_process_holds_up_the_run_and_overlaps_count_once(run, client):
    _table(run)
    got = _strips(client, picked=1)
    assert (got["first"], got["bucket_us"]) == (0, 100)
    assert got["runs"] == [{"id": 1, "lost": [0, 1, 0, 0, 1, 1, 1, 0, 0, 0]}]
    assert {p["pid"]: p["lost"] for p in got["processes"]} == {
        1: [0, 1, 0, 0, 0, 1, 1, 0, 0, 0],
        2: [0, 0, 0, 0, 1, 1, 0, 0, 0, 0],
    }
    assert {p["host"] for p in got["processes"]} == {"n1"}


def test_a_mean_is_over_all_processes_also_those_that_never_wait(run, client):
    _table(run, _row(combine="mean", processes=4))
    for params in ({}, {"picked": 1}):
        assert _strips(client, **params)["runs"][0]["lost"] == [
            *(0, 0.25, 0, 0, 0.25, 0.5, 0.25, 0, 0, 0)
        ]


def test_zooming_in_measures_again_and_cuts_the_outer_buckets(run, client):
    _table(run)
    # From inside one wait to shortly after it: 650..700 of 650..730 is lost.
    got = _strips(client, 650, 730, picked=1)
    assert got["bucket_us"] == 8
    start = [max(got["first"] + i * 8, 650) for i in range(len(got["runs"][0]["lost"]))]
    lost = dict(zip(start, got["runs"][0]["lost"]))
    assert start[0] == 650 and start[-1] < 730
    # A bucket that is cut to the window is still fully lost.
    assert lost[650] == 1
    assert all(v == 1 for at, v in lost.items() if at + 8 <= 700)
    assert all(v == 0 for at, v in lost.items() if at >= 700)
    assert _strips(client, 710, 730, picked=1)["processes"] == []


def test_only_the_picked_one_sends_its_processes(run, client):
    _table(run, _row(1, 1), _row(2, 2, filter='name == "app"'))
    got = _strips(client, picked=2)
    assert [r["id"] for r in got["runs"]] == [1, 2]
    assert [p["lost"] for p in got["processes"]] == [[1] * 10] * 2
    assert _strips(client)["processes"] == []


def test_a_window_without_length_is_refused(run, client):
    _table(run)
    r = client.get("/api/viz/bottlenecks/strips", params={"begin": 5, "end": 5})
    assert r.status_code == 400


def test_the_windows_of_a_steady_problem_span_two_steps(run, client):
    late = {"start_us": START + 50}  # so that waits do not start with a window
    _table(run, _row(1, 1, **late), _row(2, 2, pattern="steady", **late))
    bursts, steady = _items(client)
    # 1/100 of the run finds each wait almost to the microsecond.
    assert [round(m["begin"], -1) for m in bursts["worst"]] == [100, 400]
    # Each process waits twice at most, so two steps are the longest allowed
    # window, a tenth of the run, and single waits only fill half of one.
    assert [(m["begin"], m["end"]) for m in steady["worst"]] == [(430, 715)]


def _windows(*lost: float) -> list[Window]:
    return [Window(begin=i * 10, end=i * 10 + 10, lost=v) for i, v in enumerate(lost)]


def test_worst_moments_merge_neighbors_and_come_worst_first():
    bursts = _windows(0, 0.8, 1.0, 0, 0, 1.0, 0, 0)
    assert [(m.begin, m.end, round(m.lost, 2)) for m in worst_moments(bursts)] == [
        (50, 60, 1.0),
        (10, 30, 0.9),
    ]


def test_worst_moments_of_a_steady_problem_are_not_the_whole_run():
    steady = _windows(0.7, 0.72, 0.95, 0.7, 0.71, 0.69, 0.9, 0.7)
    assert [(m.begin, m.end) for m in worst_moments(steady)] == [(20, 30), (60, 70)]


def test_worst_moments_are_at_most_five_and_never_lossless():
    assert len(worst_moments(_windows(*[1, 0] * 8))) == 5
    assert worst_moments(_windows(0, 0)) == []


def test_the_run_folder_is_left_as_it_was(run, client):
    _table(run)
    assert _items(client) and _strips(client)["runs"]
    assert sorted(os.listdir(run)) == [".dftracer", "p1.pfw.gz", "p2.pfw.gz"]
    assert os.listdir(run / ".dftracer") == ["bottlenecks.pfw.gz"]


def test_a_rewritten_table_is_read_again(run, client):
    _table(run, _row(1, 1), _row(2, 2))
    assert len(_items(client)) == 2
    _table(run, _row(3, 1))
    assert [b["id"] for b in _items(client)] == [3]


def test_no_table_is_an_empty_list(client, caplog):
    caplog.set_level(logging.INFO)
    assert _items(client) == []
    assert _strips(client, picked=1)["runs"] == []
    assert "no bottleneck table at" in caplog.text


@pytest.mark.parametrize(
    "bad",
    [
        {"share": None},
        {"pattern": "sometimes"},
        {"combine": "max"},
        {"filter": "name === 1"},
        {"filter": ""},
        {"processes": 0},
        {"end_us": START},
        {"id": 1},
    ],
    ids=str,
)
def test_a_bad_row_hides_only_itself(run, client, caplog, bad):
    _table(run, _row(1, 1), {**_row(2, 2), **bad}, _row(3, 3))
    assert [b["id"] for b in _items(client)] == [1, 3]
    assert [r["id"] for r in _strips(client)["runs"]] == [1, 3]
    assert "leaving out row 1 of" in caplog.text


def test_a_filter_that_matches_nothing_is_logged_and_shows_no_loss(run, client, caplog):
    _table(run, _row(filter='name == "gone"'))
    (item,) = _items(client)
    assert (item["processes"], item["worst"]) == ([], [])
    assert _strips(client, picked=1)["runs"][0]["lost"] == [0] * 10
    assert "no event of the trace matches" in caplog.text


@pytest.mark.parametrize("broken", ["garbage", "column"])
def test_an_unusable_table_is_logged_and_ignored(run, client, caplog, broken):
    if broken == "garbage":
        _table(run)
        (run / ".dftracer" / "bottlenecks.pfw.gz").write_bytes(b"not a gzip file")
    else:
        _table(run, {k: v for k, v in _row().items() if k != "why"})
    assert _items(client) == []
    assert "cannot use the bottleneck table" in caplog.text or "leaving out row 0" in caplog.text


def test_the_table_is_above_the_raw_folder_or_inside_it(tmp_path):
    raw = tmp_path / "run" / "raw"
    # utils may keep an index here, so the folder alone does not mean a table.
    (raw / ".dftracer").mkdir(parents=True)
    write_trace(raw, [_wait(1, 0, RUN)])
    settings = Settings(trace_paths=[str(raw)], index_dir=str(tmp_path / "idx"))
    with TestClient(create_app(settings)) as c:
        assert _items(c) == []
        for at, (folder, title) in enumerate([(raw.parent, "above"), (raw, "inside")], 1):
            _table(folder, _row(title=title))
            os.utime(folder / ".dftracer" / "bottlenecks.pfw.gz", (at, at))
            assert [b["title"] for b in _items(c)] == [title]


def test_a_watched_run_has_its_own_and_a_union_of_runs_has_none(tmp_path):
    root = tmp_path / "root"
    for i, name in enumerate(("a", "b", "c")):
        (root / name / "raw").mkdir(parents=True)
        write_trace(root / name / "raw", posix(5, start=START + i * 10_000))
    _table(root / "a", _row(3, 1, filter='name == "read"'), _row(7, 2, filter='name == "read"'))
    settings = Settings(watch_root=str(root), index_dir=str(tmp_path / "idx"))
    with TestClient(create_app(settings)) as c:
        assert [b["id"] for b in _items(c, run="a")] == [3, 7]
        assert [r["id"] for r in _strips(c, run="a")["runs"]] == [3, 7]
        assert _items(c, run="b") == []
        assert _items(c) == []  # the shares are of one run, not of all three
