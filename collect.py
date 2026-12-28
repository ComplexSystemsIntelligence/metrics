#!/usr/bin/env python3
"""Daily collection run: discover repositories, query every source, upsert
tidy rows into data/<source>.csv, write data/catalog.json and
data/last_run.json. A failing or unconfigured source only logs a warning;
the process always exits 0.

With ``--auto`` (the scheduled runs) everything is collected once a day and
only the visit counts in between, so the dashboard follows new visitors
within hours instead of a day.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import logging
import sys
import time
from pathlib import Path

import yaml

import storage
from collectors import ALL, github_public
from collectors.common import HTTP, Context, SourceSkipped, log

ROOT = Path(__file__).resolve().parent
FREQUENT = ["goatcounter"]      # sources refreshed by every scheduled run
FULL_FROM_HOUR = 3              # UTC; the daily full collection is due from this hour on


def sources_due(last_run: dict, now: dt.datetime) -> list[str] | None:
    """None if today's full collection is still missing, otherwise the frequently refreshed sources.

    The decision rests on the last full run and not on the clock alone, because
    GitHub often starts scheduled runs hours late or drops them.
    """
    last = str((last_run.get("_run") or {}).get("date") or "")
    if not last:
        return None
    due = now.date() if now.hour >= FULL_FROM_HOUR else now.date() - dt.timedelta(days=1)
    return None if last < due.isoformat() else list(FREQUENT)


def load_config(path: Path) -> dict:
    try:
        return yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    except FileNotFoundError:
        log.warning("config %s not found, using defaults", path)
        return {}


def load_json(path: Path, default):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return default


def write_json(path: Path, obj) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(obj, indent=1, sort_keys=True, ensure_ascii=False) + "\n", encoding="utf-8")


def infer_type(name: str, prod: dict, overrides: dict) -> str:
    if name in overrides:
        return overrides[name]
    if name.lower().endswith(".github.io"):
        return "portal"
    if prod.get("type") == "record":
        return "record"
    if prod.get("pypi") or {"wheel", "sdist"} & set(prod.get("asset_kinds") or []):
        return "package"
    if {"book_pdf", "book_epub"} & set(prod.get("asset_kinds") or []) or prod.get("has_pages"):
        return "book"
    topics = {t.lower() for t in prod.get("topics") or []}
    if topics & {"book", "quarto", "textbook", "lecture-notes"}:
        return "book"
    return "other"


def discover(ctx: Context, previous: dict) -> str:
    try:
        ctx.repos = github_public.discover(ctx)
        return "ok"
    except Exception as exc:  # noqa: BLE001
        log.warning("repository discovery failed (%s); falling back to previous catalog", exc)
        ctx.repos = [p["repo"] for p in previous.values() if isinstance(p, dict) and p.get("repo")]
        return f"error: {exc}"


def run(data_dir: Path, cfg: dict, today: dt.date | None = None, http=None, env=None,
        only: list[str] | None = None, google_factory=None, sleep=time.sleep) -> dict:
    data_dir.mkdir(parents=True, exist_ok=True)
    ctx = Context(cfg=cfg, data_dir=data_dir, today=today or dt.datetime.now(dt.timezone.utc).date(),
                  http=http or HTTP(), sleep=sleep, google_factory=google_factory)
    if env is not None:
        ctx.env = env
    previous = load_json(data_dir / "catalog.json", {})
    status: dict[str, dict] = {"_run": {"started": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"),
                                        "date": ctx.iso()}}
    status["discovery"] = {"status": discover(ctx, previous), "repos": len(ctx.repos)}

    # seed catalog: previous info (keeps conda/pypi names if a source is down) + fresh repo data
    for name, old in previous.items():
        if isinstance(old, dict):
            keep = {k: old[k] for k in ("pypi", "conda", "zenodo", "label") if k in old}
            if keep:
                ctx.product(name).update(keep)
    for r in ctx.repos:
        p = ctx.product(r["name"])
        p.update({k: r[k] for k in ("full_name", "html_url", "description", "has_pages", "topics") if k in r})
        if r.get("pages_url"):
            p["pages_url"] = r["pages_url"]
        p["repo"] = r

    for mod in ALL:
        if only and mod.NAME not in only:
            continue
        t0 = time.time()
        st: dict = {}
        try:
            rows = mod.collect(ctx)
            added, updated = storage.upsert(data_dir / f"{mod.NAME}.csv", rows)
            st = {"status": "ok", "rows": len(rows), "added": added, "updated": updated}
            log.info("%-15s ok: %d rows (%d new, %d changed)", mod.NAME, len(rows), added, updated)
        except SourceSkipped as exc:
            st = {"status": "skipped", "message": str(exc)}
            log.warning("%-15s skipped: %s", mod.NAME, exc)
        except Exception as exc:  # noqa: BLE001
            st = {"status": "error", "message": f"{type(exc).__name__}: {exc}"[:500]}
            log.warning("%-15s failed: %s", mod.NAME, exc)
        st["seconds"] = round(time.time() - t0, 1)
        status[mod.NAME] = st

    overrides = (cfg.get("products") or {}).get("types") or {}
    labels = (cfg.get("products") or {}).get("labels") or {}
    catalog = {}
    for name, prod in sorted(ctx.catalog.items()):
        prod = dict(prod)
        prod["type"] = infer_type(name, prod, overrides)
        if name in labels:
            prod["label"] = labels[name]
        catalog[name] = prod
    last_run = load_json(data_dir / "last_run.json", {})
    if only and previous and last_run:
        # A partial run has not asked every source: keep the full catalog and the status of the others.
        ran = {**(last_run.get("_run") or {}), "partial": status["_run"]["started"]}
        write_json(data_dir / "last_run.json", {**last_run, **status, "_run": ran})
        return status
    write_json(data_dir / "catalog.json", catalog)
    write_json(data_dir / "last_run.json", status)
    return status


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--config", default=str(ROOT / "config.yaml"))
    ap.add_argument("--data-dir", default=str(ROOT / "data"))
    ap.add_argument("--only", nargs="*", help="run only these sources")
    ap.add_argument("--auto", action="store_true",
                    help="everything if today's full collection is missing, otherwise only the visit counts")
    ap.add_argument("-v", "--verbose", action="store_true")
    args = ap.parse_args(argv)
    logging.basicConfig(level=logging.DEBUG if args.verbose else logging.INFO,
                        format="%(levelname)s %(message)s", stream=sys.stdout)
    only = args.only
    if args.auto and not only:
        only = sources_due(load_json(Path(args.data_dir) / "last_run.json", {}), dt.datetime.now(dt.timezone.utc))
        log.info("scheduled run: %s", ", ".join(only) if only else "all sources")
    try:
        run(Path(args.data_dir), load_config(Path(args.config)), only=only)
    except Exception as exc:  # noqa: BLE001 - never fail the workflow
        log.warning("collection run aborted: %s", exc)
    return 0


if __name__ == "__main__":
    sys.exit(main())
