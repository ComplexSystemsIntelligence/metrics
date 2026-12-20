"""PyPI downloads from pypistats.org (daily, without mirrors).

Every repository name is checked against https://pypi.org/pypi/{name}/json
(result cached in data/cache/pypi_exists.json). A distribution only counts
if its metadata points back to the group (repository or documentation URL,
author e-mail); otherwise a same-named project of someone else would be
counted. Names not yet on PyPI are re-checked daily, so a newly published
package appears on the next run. pypistats returns roughly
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


DEFAULT_MARKERS = ["github.com/complexsystemsintelligence", "complexsystemsintelligence.github.io",
                   "abonyilab", "uni-pannon.hu"]


def owner_markers(ctx: Context) -> list[str]:
    cfg = ctx.section("pypi")
    markers = cfg.get("owner_markers")
    if not markers:
        markers = DEFAULT_MARKERS + [f"github.com/{ctx.owner}"]
    return [str(m).lower() for m in markers if m]


def is_ours(info: dict, markers: list[str]) -> bool:
    """True if the PyPI metadata points to the group (repository URL, docs URL or author e-mail).

    A repository name can collide with someone else's distribution on PyPI
    (for example ``data-mining``); such projects must not be counted.
    """
    fields = [info.get(k) or "" for k in ("home_page", "download_url", "author", "author_email",
                                           "maintainer", "maintainer_email")]
    fields += list((info.get("project_urls") or {}).values())
    blob = " ".join(str(f) for f in fields).lower()
    return any(m in blob for m in markers)


def check_pypi(ctx: Context, name: str, cache: dict, trusted: bool = False) -> str:
    """'owned', 'foreign' or 'missing' (cached; missing names are re-checked often)."""
    cfg = ctx.section("pypi")
    hit = cache.get(name)
    if hit and "owned" in hit:
        try:
            age = (ctx.today - dt.date.fromisoformat(hit["checked"])).days
        except (KeyError, ValueError):
            age = 10**6
        max_age = 30 if hit.get("exists") else int(cfg.get("recheck_missing_days", 1))
        if age < max_age:
            if not hit.get("exists"):
                return "missing"
            return "owned" if (hit.get("owned") or trusted) else "foreign"
    data = ctx.http.get_json(PYPI_JSON.format(name=name), allow_404=True)
    info = (data or {}).get("info") or {}
    exists = bool(info)
    owned = exists and is_ours(info, owner_markers(ctx))
    cache[name] = {"exists": exists, "owned": owned, "checked": ctx.iso()}
    if not exists:
        return "missing"
    return "owned" if (owned or trusted) else "foreign"


def collect(ctx: Context) -> list[dict]:
    cfg = ctx.section("pypi")
    pause = float(cfg.get("sleep_seconds", 1.0))
    cache = ctx.load_state("pypi_exists")
    rows: list[dict] = []
    errors = 0
    found = 0
    trusted = {norm_name(x) for x in (cfg.get("extra") or {})}
    try:
        for pname, item in sorted(candidates(ctx).items()):
            try:
                state = check_pypi(ctx, pname, cache, trusted=pname in trusted)
            except Exception as exc:  # noqa: BLE001
                log.warning("pypi check %s: %s", pname, exc)
                errors += 1
                continue
            if state != "owned":
                if state == "foreign":
                    log.info("pypi: %s exists but belongs to someone else, skipped", pname)
                prod = ctx.catalog.get(item)
                if prod and prod.get("pypi") == pname:
                    prod.pop("pypi", None)   # drop a stale or wrong mapping from the previous catalog
                    prod.pop("conda", None)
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
