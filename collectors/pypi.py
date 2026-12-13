"""PyPI downloads from pypistats.org (daily, without mirrors).

Every repository name is checked against https://pypi.org/pypi/{name}/json
(result cached in data/cache/pypi_exists.json). pypistats returns roughly
the last 180 days, so the first run back-fills history and later runs
upsert the overlapping days.
"""
from __future__ import annotations

import datetime as dt

from .common import Context, log, norm_name, row

NAME = "pypi"
PYPI_JSON = "https://pypi.org/pypi/{name}/json"
PYPISTATS = "https://pypistats.org/api/packages/{name}/overall"


def candidates(ctx: Context) -> dict[str, str]:
    """pypi name -> item (repo) to try."""
    cfg = ctx.section("pypi")
    exclude = {norm_name(x) for x in (cfg.get("exclude") or [])}
    out: dict[str, str] = {}
    for repo in ctx.repos:
        if repo["name"].lower().endswith(".github.io"):
            continue
        n = norm_name(repo["name"])
        if n and n not in exclude:
            out[n] = repo["name"]
    for pname, repo in (cfg.get("extra") or {}).items():
        n = norm_name(pname)
        if n and n not in exclude:
            out[n] = repo or n
    return out


def exists_on_pypi(ctx: Context, name: str, cache: dict) -> bool:
    cfg = ctx.section("pypi")
    hit = cache.get(name)
    if hit:
        try:
            age = (ctx.today - dt.date.fromisoformat(hit["checked"])).days
        except (KeyError, ValueError):
            age = 10**6
        max_age = 30 if hit.get("exists") else int(cfg.get("recheck_missing_days", 7))
        if age < max_age:
            return bool(hit.get("exists"))
    data = ctx.http.get_json(PYPI_JSON.format(name=name), allow_404=True)
    exists = bool(data and data.get("info"))
    cache[name] = {"exists": exists, "checked": ctx.iso()}
    return exists


def collect(ctx: Context) -> list[dict]:
    cfg = ctx.section("pypi")
    pause = float(cfg.get("sleep_seconds", 1.0))
    cache = ctx.load_state("pypi_exists")
    rows: list[dict] = []
    errors = 0
    found = 0
    try:
        for pname, item in sorted(candidates(ctx).items()):
            try:
                if not exists_on_pypi(ctx, pname, cache):
                    continue
            except Exception as exc:  # noqa: BLE001
                log.warning("pypi exists check %s: %s", pname, exc)
                errors += 1
                continue
            found += 1
            ctx.product(item)["pypi"] = pname
            try:
                ctx.sleep(pause)
                data = ctx.http.get_json(PYPISTATS.format(name=pname), params={"mirrors": "false"}, allow_404=True)
            except Exception as exc:  # noqa: BLE001
                log.warning("pypistats %s: %s", pname, exc)
                errors += 1
                continue
            for rec in (data or {}).get("data") or []:
                if rec.get("category") not in (None, "without_mirrors"):
                    continue
                rows.append(row(rec["date"], NAME, item, "downloads", rec.get("downloads", 0)))
    finally:
        ctx.save_state("pypi_exists", cache)
    if found and errors >= found:
        raise RuntimeError("pypistats requests failed")
    return rows
