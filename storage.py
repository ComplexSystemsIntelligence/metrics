"""Tidy long-format CSV storage shared by all collectors.

Every source writes ``data/<source>.csv`` with the columns
``date, source, item, dim, metric, value``. Rows are upserted on the key
``(date, source, item, dim, metric)``: a newer value replaces an older one,
so overlapping API windows (GitHub traffic, pypistats, GA4...) never create
duplicates and re-running a day is harmless.
"""
from __future__ import annotations

import csv
import math
import os
import tempfile
from pathlib import Path
from typing import Iterable

FIELDS = ["date", "source", "item", "dim", "metric", "value"]
KEY = ("date", "source", "item", "dim", "metric")


def fmt_value(value) -> str:
    """Compact, deterministic text form of a number (ints without '.0')."""
    if value is None or value == "":
        return ""
    try:
        f = float(value)
    except (TypeError, ValueError):
        return str(value)
    if math.isnan(f) or math.isinf(f):
        return ""
    if f.is_integer():
        return str(int(f))
    return f"{f:.4f}".rstrip("0").rstrip(".")


def normalize_row(row: dict) -> dict:
    out = {k: ("" if row.get(k) is None else str(row.get(k))) for k in FIELDS}
    out["date"] = out["date"][:10]
    out["value"] = fmt_value(row.get("value"))
    # keep CSV single-line and tidy
    for k in ("item", "dim", "metric"):
        out[k] = out[k].replace("\r", " ").replace("\n", " ").strip()
    return out


def read_rows(path: str | os.PathLike) -> list[dict]:
    p = Path(path)
    if not p.exists() or p.stat().st_size == 0:
        return []
    with p.open(newline="", encoding="utf-8") as fh:
        return [dict(r) for r in csv.DictReader(fh)]


def upsert(path: str | os.PathLike, rows: Iterable[dict]) -> tuple[int, int]:
    """Insert or replace rows; returns (added, updated). File stays sorted."""
    p = Path(path)
    existing = {tuple(r[k] for k in KEY): r for r in read_rows(p)}
    added = updated = 0
    for raw in rows:
        r = normalize_row(raw)
        if not r["date"] or not r["metric"] or r["value"] == "":
            continue
        key = tuple(r[k] for k in KEY)
        old = existing.get(key)
        if old is None:
            added += 1
        elif old.get("value") != r["value"]:
            updated += 1
        existing[key] = r
    if not existing and not p.exists():
        return 0, 0
    ordered = sorted(existing.values(), key=lambda r: tuple(r[k] for k in KEY))
    p.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=p.parent, prefix=".tmp_", suffix=".csv")
    with os.fdopen(fd, "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=FIELDS, lineterminator="\n")
        w.writeheader()
        w.writerows(ordered)
    os.replace(tmp, p)
    return added, updated
