"""Google Analytics 4 (abonyilab.com) via the Analytics Data API runReport."""
from __future__ import annotations

from .common import Context, log, row
from .google_api import clients

NAME = "ga4"

# (name, dimensions, metrics -> stored metric names, optional filter)
REPORTS = [
    ("totals", ["date"], {"activeUsers": "active_users", "screenPageViews": "pageviews", "sessions": "sessions"}, None),
    ("pages", ["date", "pagePath"], {"screenPageViews": "page_views", "activeUsers": "page_users"}, None),
    ("sources", ["date", "sessionSource"], {"sessions": "source_sessions"}, None),
    ("countries", ["date", "country"], {"activeUsers": "country_users"}, None),
    ("events", ["date", "eventName", "linkUrl"], {"eventCount": "event_{eventName}"},
     {"filter": {"fieldName": "eventName", "inListFilter": {"values": ["click", "file_download"]}}}),
]


def ga_date(s: str) -> str:
    s = str(s)
    return f"{s[:4]}-{s[4:6]}-{s[6:8]}" if len(s) == 8 and s.isdigit() else s[:10]


def parse_report(resp: dict, dims: list[str], metric_map: dict, item: str) -> list[dict]:
    """Turn a runReport response (REST JSON shape) into tidy rows."""
    dh = [h.get("name") for h in resp.get("dimensionHeaders") or []] or dims
    mh = [h.get("name") for h in resp.get("metricHeaders") or []] or list(metric_map)
    out = []
    for r in resp.get("rows") or []:
        dv = {dh[i]: (v.get("value") or "") for i, v in enumerate(r.get("dimensionValues") or [])}
        date = ga_date(dv.pop("date", ""))
        event = dv.pop("eventName", "")
        dim = next(iter(dv.values()), "") if dv else ""
        for i, mv in enumerate(r.get("metricValues") or []):
            mname = mh[i]
            stored = metric_map.get(mname, mname).replace("{eventName}", event)
            out.append(row(date, NAME, item, stored, mv.get("value", 0), dim=dim))
    return out


def collect(ctx: Context) -> list[dict]:
    cfg = ctx.section("ga4")
    g = clients(ctx)
    prop = ctx.secret("GA4_PROPERTY_ID") or str(cfg.get("property_id", "439259975"))
    item = cfg.get("site_label", "abonyilab.com")
    days = int(cfg.get("days", 3))
    date_range = [{"startDate": ctx.iso(days - 1), "endDate": ctx.iso()}]
    rows: list[dict] = []
    ok = 0
    for name, dims, metric_map, flt in REPORTS:
        body = {
            "dateRanges": date_range,
            "dimensions": [{"name": d} for d in dims],
            "metrics": [{"name": m} for m in metric_map],
            "limit": 10000,
        }
        if flt:
            body["dimensionFilter"] = flt
        try:
            resp = g.run_report(prop, body)
        except Exception as exc:  # noqa: BLE001
            log.warning("ga4 report %s: %s", name, exc)
            continue
        ok += 1
        rows += parse_report(resp, dims, metric_map, item)
    if ok == 0:
        raise RuntimeError("all GA4 reports failed")
    return rows
