"""GoatCounter page visits for the books on GitHub Pages.

Books are served at complexsystemsintelligence.github.io/<repo>/, so the first
path segment identifies the repository. Visits per path and day are upserted
for the last few days; referrers are fetched per day so they can be summed.
"""
from __future__ import annotations

import datetime as dt

from .common import Context, SourceSkipped, log, row

NAME = "goatcounter"


def base_url(site: str) -> str:
    site = site.strip().rstrip("/")
    if site.startswith("http"):
        return site.removesuffix("/api/v0") + "/api/v0"
    if "." in site:
        return f"https://{site}/api/v0"
    return f"https://{site}.goatcounter.com/api/v0"


def map_path(path: str, repo_names: list[str], path_map: dict, portal: str) -> str:
    p = path or "/"
    for prefix, repo in sorted((path_map or {}).items(), key=lambda kv: -len(kv[0])):
        if p.startswith(prefix):
            return repo
    seg = p.lstrip("/").split("/", 1)[0].lower()
    for n in repo_names:
        if n.lower() == seg:
            return n
    return portal


def collect(ctx: Context) -> list[dict]:
    site, token = ctx.secret("GOATCOUNTER_SITE"), ctx.secret("GOATCOUNTER_TOKEN")
    if not site or not token:
        raise SourceSkipped("GOATCOUNTER_SITE / GOATCOUNTER_TOKEN not set")
    cfg = ctx.section("goatcounter")
    days = int(cfg.get("days", 3))
    api = base_url(site)
    headers = {"Authorization": f"Bearer {token}", "Content-Type": "application/json"}
    names = ctx.repo_names()
    portal = next((n for n in names if n.lower().endswith(".github.io")), "portal")
    start, end = ctx.iso(days - 1), ctx.iso()
    rows: list[dict] = []

    exclude: list[int] = []
    for _ in range(50):  # pagination via exclude_paths
        params = {"start": start, "end": end, "limit": 100, "daily": "true"}
        if exclude:
            params["exclude_paths"] = exclude
        try:
            data = ctx.http.get_json(f"{api}/stats/hits", params=params, headers=headers) or {}
        except Exception as exc:  # noqa: BLE001
            # GoatCounter answers 404 while a site has not recorded any pageview yet.
            if "404" in str(exc):
                log.info("goatcounter: no pageviews recorded yet")
                data = {}
            else:
                raise
        hits = data.get("hits") or []
        for h in hits:
            if h.get("event"):
                continue
            path = h.get("path", "")
            item = map_path(path, names, cfg.get("path_map") or {}, portal)
            for s in h.get("stats") or []:
                val = s.get("daily")
                if val is None:
                    val = sum(s.get("hourly") or [])
                rows.append(row(s["day"], NAME, item, "visits", val, dim=path))
            if h.get("path_id") is not None:
                exclude.append(h["path_id"])
        if not data.get("more") or not hits:
            break
        ctx.sleep(0.3)

    for i in range(days):
        day = ctx.today - dt.timedelta(days=i)
        try:
            refs = ctx.http.get_json(f"{api}/stats/toprefs", headers=headers,
                                     params={"start": day.isoformat(), "end": day.isoformat(), "limit": 100}) or {}
        except Exception as exc:  # noqa: BLE001
            log.warning("goatcounter toprefs %s: %s", day, exc)
            continue
        for r in refs.get("stats") or []:
            name = r.get("name") or "(direct)"
            rows.append(row(day, NAME, "all", "referrer_visits", r.get("count", 0), dim=name))
        ctx.sleep(0.3)
    return rows
