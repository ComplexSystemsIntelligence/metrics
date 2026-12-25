"""GoatCounter page visits for the books on GitHub Pages.

Books are served at complexsystemsintelligence.github.io/<repo>/, so the first
path segment identifies the repository. Visits per path and day are upserted
for the last few days; referrers are fetched per day so they can be summed.

Websites outside GitHub Pages (``goatcounter.sites``) share the same account.
Their pages carry a fixed path prefix, and their visits and referrers are
stored under the site label.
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


def site_of(path: str, sites: list[dict] | None) -> str | None:
    """Label of the configured website the path belongs to, if any."""
    for s in sites or []:
        prefix = "/" + s["prefix"].strip("/")
        if path == prefix or path.startswith(prefix + "/"):
            return s["label"]
    return None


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
    sites = cfg.get("sites") or []
    site_days: dict[tuple, dict[int, int]] = {}      # (site, day) -> {path_id: visits}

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
            website = site_of(path, sites)
            item = website or map_path(path, names, cfg.get("path_map") or {}, portal)
            for s in h.get("stats") or []:
                val = s.get("daily")
                if val is None:
                    val = sum(s.get("hourly") or [])
                rows.append(row(s["day"], NAME, item, "visits", val, dim=path))
                if website and val and h.get("path_id") is not None:
                    site_days.setdefault((website, s["day"]), {})[h["path_id"]] = val
            if h.get("path_id") is not None:
                exclude.append(h["path_id"])
        if not data.get("more") or not hits:
            break
        ctx.sleep(0.3)

    for i in range(days):       # "all" covers every page of the account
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

    for (website, day), visits in sorted(site_days.items()):
        total: dict[str, int] = {}
        for path_id, count in visits.items():
            try:
                data = ctx.http.get_json(f"{api}/stats/hits/{path_id}", headers=headers,
                                         params={"start": day, "end": day, "limit": 100}) or {}
            except Exception as exc:  # noqa: BLE001
                log.warning("goatcounter referrers %s %s: %s", website, day, exc)
                continue
            refs = data.get("refs") or []
            if sum(r.get("count", 0) for r in refs) > count:
                log.warning("goatcounter referrers %s %s: more referrers than visits, skipped", website, day)
                continue
            for r in refs:
                name = r.get("name") or "(direct)"
                total[name] = total.get(name, 0) + r.get("count", 0)
            ctx.sleep(0.3)
        for name, n in total.items():
            rows.append(row(day, NAME, website, "referrer_visits", n, dim=name))
    return rows
