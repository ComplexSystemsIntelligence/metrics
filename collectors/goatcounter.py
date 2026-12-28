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
from zoneinfo import ZoneInfo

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


def _utc(day, time: str, tz: str) -> str:
    local = dt.datetime.fromisoformat(f"{day}T{time}").replace(tzinfo=ZoneInfo(tz))
    return local.astimezone(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def day_start(day, tz: str = "UTC") -> str:
    """Start of the day in the time zone of the GoatCounter account.

    The API takes UTC times but reports the visits per day in the time zone of
    the account; with UTC days the first hours after midnight would be missing
    from one figure and present in the other.
    """
    return _utc(day, "00:00:00", tz)


def day_end(day, tz: str = "UTC") -> str:
    """A bare date means midnight at its start, which would leave the day itself out."""
    return _utc(day, "23:59:59", tz)


def get_hits(ctx: Context, url: str, params: dict, headers: dict) -> dict:
    """GoatCounter now and then answers a valid request with 404; ask again before giving up."""
    for attempt in range(4):
        try:
            return ctx.http.get_json(url, params=params, headers=headers) or {}
        except Exception as exc:  # noqa: BLE001
            if "404" not in str(exc) or attempt == 3:
                raise
            log.info("goatcounter: 404, asking again")
            ctx.sleep(5 * (attempt + 1))
    return {}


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
    tz = cfg.get("timezone") or "UTC"
    start, end = day_start(ctx.iso(days - 1), tz), day_end(ctx.iso(), tz)
    rows: list[dict] = []
    sites = cfg.get("sites") or []
    site_days: dict[tuple, dict[int, int]] = {}      # (site, day) -> {path_id: visits}

    seen: list[int] = []
    for _ in range(50):  # pagination via exclude_paths
        params = {"start": start, "end": end, "limit": 100, "daily": "true"}
        if seen:
            # One comma-separated value: a repeated parameter is only honoured
            # once, so every page would return the same paths again.
            params["exclude_paths"] = ",".join(map(str, seen))
        data = get_hits(ctx, f"{api}/stats/hits", params, headers)
        hits = [h for h in data.get("hits") or [] if h.get("path_id") not in seen]
        for h in hits:
            if h.get("event"):
                continue
            path = h.get("path", "")
            website = site_of(path, sites)
            item = website or map_path(path, names, cfg.get("path_map") or {}, portal)
            for s in h.get("stats") or []:
                if s["day"] > ctx.iso():      # the API pads the range with the next day
                    continue
                val = s.get("daily")
                if val is None:
                    val = sum(s.get("hourly") or [])
                rows.append(row(s["day"], NAME, item, "visits", val, dim=path))
                if website and val and h.get("path_id") is not None:
                    site_days.setdefault((website, s["day"]), {})[h["path_id"]] = val
            if h.get("path_id") is not None:
                seen.append(h["path_id"])
        if not data.get("more") or not hits:
            break
        ctx.sleep(0.3)

    for i in range(days):       # "all" covers every page of the account
        day = ctx.today - dt.timedelta(days=i)
        try:
            refs = ctx.http.get_json(f"{api}/stats/toprefs", headers=headers,
                                     params={"start": day_start(day, tz), "end": day_end(day, tz), "limit": 100}) or {}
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
                                         params={"start": day_start(day, tz), "end": day_end(day, tz), "limit": 100}) or {}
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
