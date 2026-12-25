"""The bottleneck tables next to a run: present, missing and unusable."""

import logging
import os

import pytest
from traces import posix, write_table, write_trace  # noqa: E402

pytest.importorskip("dftracer.utils")

from dftracer.dashboard.config import Settings  # noqa: E402
from dftracer.dashboard.server import create_app  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

START = 1_000_000  # where posix() puts the first event


def _bottleneck(id: int, rank: int) -> dict:
    return {
        "id": id,
        "rank": rank,
        "title": f"problem {id}",
        "layer": "fetch_data",
        "lost_us": 500,
        "share": 0.5,
        "why": "because",
        "suggestion": "do this",
    }


def _region(bottleneck: int, start: int) -> dict:
    return {
        "bottleneck": bottleneck,
        "start_us": START + start,
        "end_us": START + start + 50,
        "lost_us": 80,
        "longest_us": 50,
        "pids": [1, 2],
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
        regions or [_region(3, 200), _region(3, 100), _region(7, 0)],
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


def test_items_are_ranked_and_hold_their_occurrences_in_order(run, tmp_path):
    _tables(run)
    items = _get(run, tmp_path / "idx")
    assert [(b["id"], b["rank"], b["share"]) for b in items] == [(3, 1, 0.5), (7, 2, 0.5)]
    assert [(r["begin"], r["end"], r["pids"]) for r in items[0]["regions"]] == [
        (100, 150, [1, 2]),
        (200, 250, [1, 2]),
    ]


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


@pytest.mark.parametrize("broken", ["garbage", "no regions", "column", "region column", "null"])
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
        _tables(run, regions=[_drop(_region(3, 0), "pids")])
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
