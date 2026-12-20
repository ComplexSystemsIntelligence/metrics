"""Google Search Console search analytics (clicks, impressions, position)."""
from __future__ import annotations

from .common import Context, log, row
from .google_api import clients

NAME = "search_console"

QUERIES = [("totals", ["date"], ""), ("query", ["date", "query"], "query_"), ("page", ["date", "page"], "page_")]


def parse_rows(resp: dict, prefix: str, item: str) -> list[dict]:
    out = []
    for r in resp.get("rows") or []:
        keys = r.get("keys") or []
        date = keys[0] if keys else ""
        dim = keys[1] if len(keys) > 1 else ""
        for m in ("clicks", "impressions", "position"):
            if m in r:
                out.append(row(date, NAME, item, f"{prefix}{m}", r[m], dim=dim))
    return out


def sites(ctx: Context) -> list[tuple[str, str]]:
    """(site_url, label) pairs: the legacy single site plus ``search_console.sites``."""
    cfg = ctx.section("search_console")
    out: list[tuple[str, str]] = []
    main = ctx.secret("GSC_SITE_URL") or cfg.get("site_url")
    if main:
        out.append((main, cfg.get("site_label", "abonyilab.com")))
    for s in cfg.get("sites") or []:
        url = s.get("site_url") if isinstance(s, dict) else str(s)
        label = (s.get("label") if isinstance(s, dict) else None) or url
        if url and url not in {u for u, _ in out}:
            out.append((url, label))
    return out or [("sc-domain:abonyilab.com", "abonyilab.com")]


def collect(ctx: Context) -> list[dict]:
    cfg = ctx.section("search_console")
    g = clients(ctx)
    days = int(cfg.get("days", 10))
    rows: list[dict] = []
    ok = 0
    failures: list[str] = []
    for site, item in sites(ctx):
        for name, dims, prefix in QUERIES:
            start_row = 0
            try:
                while True:
                    body = {"startDate": ctx.iso(days - 1), "endDate": ctx.iso(), "dimensions": dims,
                            "rowLimit": 25000, "startRow": start_row, "dataState": "all"}
                    resp = g.gsc_query(site, body) or {}
                    got = resp.get("rows") or []
                    rows += parse_rows(resp, prefix, item)
                    if len(got) < 25000:
                        break
                    start_row += 25000
                ok += 1
            except Exception as exc:  # noqa: BLE001
                log.warning("search_console %s %s: %s", site, name, exc)
                failures.append(f"{site}: {str(exc)[:160]}")
    if ok == 0:
        raise RuntimeError("all Search Console queries failed; first error: " + (failures[0] if failures else "?"))
    return rows
