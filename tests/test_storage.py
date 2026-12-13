import csv

import storage


def rows(v=5):
    return [
        {"date": "2026-12-02", "source": "pypi", "item": "b", "dim": "", "metric": "downloads", "value": v},
        {"date": "2026-12-01", "source": "pypi", "item": "a", "dim": "", "metric": "downloads", "value": 3},
        {"date": "2026-12-01", "source": "pypi", "item": "a", "dim": "x", "metric": "downloads", "value": 1.5},
    ]


def test_upsert_is_idempotent(tmp_path):
    p = tmp_path / "pypi.csv"
    assert storage.upsert(p, rows()) == (3, 0)
    first = p.read_text()
    assert storage.upsert(p, rows()) == (0, 0)
    assert p.read_text() == first
    assert len(storage.read_rows(p)) == 3


def test_upsert_replaces_value_and_keeps_sorted(tmp_path):
    p = tmp_path / "pypi.csv"
    storage.upsert(p, rows())
    assert storage.upsert(p, rows(v=9)) == (0, 1)
    data = storage.read_rows(p)
    assert [r["date"] for r in data] == sorted(r["date"] for r in data)
    assert {r["item"]: r["value"] for r in data if r["dim"] == ""}["b"] == "9"
    with p.open() as fh:
        assert next(csv.reader(fh)) == storage.FIELDS


def test_fmt_value():
    assert storage.fmt_value(3.0) == "3"
    assert storage.fmt_value(2.50) == "2.5"
    assert storage.fmt_value(1 / 3) == "0.3333"
    assert storage.fmt_value("7") == "7"
    assert storage.fmt_value(None) == ""


def test_rows_without_value_are_dropped(tmp_path):
    p = tmp_path / "x.csv"
    storage.upsert(p, [{"date": "2026-12-01", "source": "s", "item": "i", "dim": "", "metric": "m", "value": None}])
    assert storage.read_rows(p) == []


def test_date_truncated_and_newlines_removed(tmp_path):
    p = tmp_path / "x.csv"
    storage.upsert(p, [{"date": "2026-12-01T00:00:00Z", "source": "s", "item": "i", "dim": "a\nb", "metric": "m", "value": 1}])
    r = storage.read_rows(p)[0]
    assert r["date"] == "2026-12-01" and r["dim"] == "a b"
