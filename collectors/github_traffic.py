"""GitHub traffic (needs GH_TRAFFIC_TOKEN with Administration: read).

Daily views/clones are upserted by date (the API returns overlapping
14-day windows). Referrers and popular paths are only available as 14-day
totals, so they are stored as a snapshot dated with the collection day.
"""
from __future__ import annotations

from .common import Context, SourceSkipped, log, row
from .github_public import API, gh_headers

NAME = "github_traffic"


def collect(ctx: Context) -> list[dict]:
    token = ctx.secret("GH_TRAFFIC_TOKEN")
    if not token:
        raise SourceSkipped("GH_TRAFFIC_TOKEN not set")
    headers = gh_headers(token)
    today = ctx.iso()
    rows: list[dict] = []
    failures = 0
    for repo in ctx.repos:
        name, full = repo["name"], repo["full_name"]
        base = f"{API}/repos/{full}/traffic"
        try:
            views = ctx.http.get_json(f"{base}/views", params={"per": "day"}, headers=headers) or {}
            for v in views.get("views") or []:
                d = v["timestamp"][:10]
                rows.append(row(d, NAME, name, "views", v.get("count", 0)))
                rows.append(row(d, NAME, name, "view_uniques", v.get("uniques", 0)))
            clones = ctx.http.get_json(f"{base}/clones", params={"per": "day"}, headers=headers) or {}
            for c in clones.get("clones") or []:
                d = c["timestamp"][:10]
                rows.append(row(d, NAME, name, "clones", c.get("count", 0)))
                rows.append(row(d, NAME, name, "clone_uniques", c.get("uniques", 0)))
            for ref in ctx.http.get_json(f"{base}/popular/referrers", headers=headers) or []:
                rows.append(row(today, NAME, name, "referrer_14d_views", ref.get("count", 0), dim=ref.get("referrer", "")))
                rows.append(row(today, NAME, name, "referrer_14d_uniques", ref.get("uniques", 0), dim=ref.get("referrer", "")))
            for p in ctx.http.get_json(f"{base}/popular/paths", headers=headers) or []:
                rows.append(row(today, NAME, name, "path_14d_views", p.get("count", 0), dim=p.get("path", "")))
                rows.append(row(today, NAME, name, "path_14d_uniques", p.get("uniques", 0), dim=p.get("path", "")))
        except Exception as exc:  # noqa: BLE001
            failures += 1
            log.warning("github_traffic %s: %s", full, exc)
    if ctx.repos and failures == len(ctx.repos):
        raise RuntimeError("traffic API failed for every repository (token permissions?)")
    return rows
