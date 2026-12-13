"""conda-forge downloads (cumulative sum of files[].ndownloads, daily snapshot).

Anaconda's counters are cached and refreshed irregularly, so day-to-day
differences can be lumpy; only the cumulative total is reliable.
"""
from __future__ import annotations

from .common import Context, log, norm_name, row

NAME = "conda"
API = "https://api.anaconda.org/package/{channel}/{name}"


def collect(ctx: Context) -> list[dict]:
    cfg = ctx.section("conda")
    channel = cfg.get("channel", "conda-forge")
    pause = float(cfg.get("sleep_seconds", 0.5))
    names: dict[str, str] = {}
    for item, prod in ctx.catalog.items():
        if prod.get("pypi"):
            names[norm_name(prod["pypi"])] = item
    for cname, item in (cfg.get("extra") or {}).items():
        names[str(cname)] = item or str(cname)
    rows: list[dict] = []
    today = ctx.iso()
    for cname, item in sorted(names.items()):
        try:
            ctx.sleep(pause)
            data = ctx.http.get_json(API.format(channel=channel, name=cname), allow_404=True)
        except Exception as exc:  # noqa: BLE001
            log.warning("conda %s: %s", cname, exc)
            continue
        if not data:
            continue  # not on conda-forge
        total = sum(int(f.get("ndownloads") or 0) for f in data.get("files") or [])
        rows.append(row(today, NAME, item, "downloads", total))
        ctx.product(item)["conda"] = cname
    return rows
