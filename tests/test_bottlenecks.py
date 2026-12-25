"""The bottleneck tables next to a run: present, missing and unusable."""

import logging
import os

import pytest
from traces import posix, write_table, write_trace  # noqa: E402

pytest.importorskip("dftracer.utils")

from dftracer.dashboard.config import Settings  # noqa: E402
from dftracer.dashboard.data.bottlenecks import Window, worst_moments  # noqa: E402
from dftracer.dashboard.server import create_app  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

START = 1_000_000  # where posix() puts the first event


def _bottleneck(id: int, rank: int) -> dict:
    return {
        "id": id,
        "rank": rank,
        "title": f"problem {id}",
        "layer": "fetch_data",
        "pattern": "steady",
        "lost_us": 500,
        "share": 0.5,
        "share_of": "the run",
        "why": "because",
        "suggestion": "do this",
    }


def _region(bottleneck: int, start: int, lost: int, pid: int | None = None) -> dict:
    return {
        "bottleneck": bottleneck,
        "start_us": START + start,
        "end_us": START + start + 100,
        "host": None if pid is None else "n1",
        "pid": pid,
        "lost_us": lost,
    }


def _tables(run, bottlenecks=None, regions=None) -> None:
    write_table(
        run / ".dftracer" / "bottlenecks.pfw.gz",
        "bottlenecks",
        bottlenecks or [_bottleneck(7, 2), _bottleneck(3, 1)],
    )
    write_table(
        run / ".dftracer" / "regions.pfw.gz",
        "regions",
        regions
        or [
            _region(3, 200, 90),
            _region(3, 200, 80, pid=1),
            _region(3, 100, 40, pid=2),
            _region(3, 100, 30),
            _region(7, 0, 10),
        ],
    )


def _get(run, index, **params) -> list[dict]:
    with TestClient(create_app(Settings(trace_paths=[str(run)], index_dir=str(index)))) as c:
        assert c.get("/api/info").json()["num_events"] == 5  # the dashboard itself works
        r = c.get("/api/viz/bottlenecks", params=params)
        assert r.status_code == 200
        return r.json()["bottlenecks"]


@pytest.fixture
def run(tmp_path):
    folder = tmp_path / "run"
    folder.mkdir()
    write_trace(folder, posix(5))
    return folder


def test_items_are_ranked_and_the_whole_run_is_not_an_average(run, tmp_path):
    _tables(run)
    items = _get(run, tmp_path / "idx")
    assert [(b["id"], b["rank"]) for b in items] == [(3, 1), (7, 2)]
    assert items[0]["windows"] == [
        {"begin": 100, "end": 200, "lost": 0.3},
        {"begin": 200, "end": 300, "lost": 0.9},
    ]
    # No row for a process in a window means it lost nothing there.
    assert items[0]["processes"] == [
        {"host": "n1", "pid": 1, "lost": [0.0, 0.8]},
        {"host": "n1", "pid": 2, "lost": [0.4, 0.0]},
    ]
    assert items[0]["worst"] == [{"begin": 200, "end": 300, "lost": 0.9}]
    assert items[1]["processes"] == []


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


def test_the_run_folder_is_left_as_it_was(run, tmp_path):
    _tables(run)
    assert _get(run, tmp_path / "idx")
    assert sorted(os.listdir(run)) == [".dftracer", "t.pfw.gz"]
    assert sorted(os.listdir(run / ".dftracer")) == ["bottlenecks.pfw.gz", "regions.pfw.gz"]


def test_a_rewritten_table_is_read_again(run, tmp_path):
    _tables(run)
    assert len(_get(run, tmp_path / "idx")) == 2
    _tables(run, bottlenecks=[_bottleneck(3, 1)])
    assert [b["id"] for b in _get(run, tmp_path / "idx")] == [3]


def test_no_tables_is_an_empty_list(run, tmp_path, caplog):
    caplog.set_level(logging.INFO)
    assert _get(run, tmp_path / "idx") == []
    assert "no bottleneck tables in" in caplog.text


def _drop(row: dict, key: str) -> dict:
    return {k: v for k, v in row.items() if k != key}


@pytest.mark.parametrize(
    "broken", ["garbage", "no regions", "column", "region column", "null", "no whole-run rows"]
)
def test_an_unusable_table_is_logged_and_ignored(run, tmp_path, caplog, broken):
    _tables(run)
    folder = run / ".dftracer"
    if broken == "garbage":
        (folder / "regions.pfw.gz").write_bytes(b"not a gzip file")
    elif broken == "no regions":
        (folder / "regions.pfw.gz").unlink()
    elif broken == "column":
        _tables(run, bottlenecks=[_drop(_bottleneck(3, 1), "why")])
    elif broken == "region column":
        _tables(run, regions=[_drop(_region(3, 0, 10), "pid")])
    elif broken == "no whole-run rows":
        _tables(run, regions=[_region(3, 0, 10, pid=1), _region(7, 0, 10)])
    else:
        _tables(run, bottlenecks=[_bottleneck(3, 1), {**_bottleneck(7, 2), "share": None}])
    assert _get(run, tmp_path / "idx") == []
    assert "cannot use the bottleneck tables" in caplog.text


def test_a_watched_run_has_its_own_and_a_union_of_runs_has_none(tmp_path):
    root = tmp_path / "root"
    for i, name in enumerate(("a", "b", "c")):
        (root / name / "raw").mkdir(parents=True)
        write_trace(root / name / "raw", posix(5, start=START + i * 10_000))
    _tables(root / "a")
    settings = Settings(watch_root=str(root), index_dir=str(tmp_path / "idx"))
    with TestClient(create_app(settings)) as c:

        def ids(**params):
            return [
                b["id"] for b in c.get("/api/viz/bottlenecks", params=params).json()["bottlenecks"]
            ]

        assert ids(run="a") == [3, 7]
        assert ids(run="b") == []
        assert ids() == []  # the shares are of one run, not of all three
