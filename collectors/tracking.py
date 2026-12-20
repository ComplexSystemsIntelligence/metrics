"""Tracking coverage of the GitHub Pages sites.

Visits to the online books and package documentation are only counted if the
page carries the GoatCounter snippet. Every run fetches the start page of each
site (and of a few configured sub-pages) and records whether the GoatCounter
and Google Analytics snippets are present, so a new site that is not yet
measured shows up on the dashboard instead of silently reporting zero.

Rows: ``tracking,<repo>,<url>,goatcounter|ga4,1|0`` as a daily snapshot.
"""
from __future__ import annotations

from .common import Context, log, row

NAME = "tracking"

MARKERS = {
    "goatcounter": ("gc.zgo.at", "goatcounter.com/count", "data-goatcounter"),
    "ga4": ("googletagmanager.com/gtag/js", "gtag('config'", 'gtag("config"'),
}


def is_redirect(html: str) -> bool:
    """A small page that only forwards the visitor elsewhere (moved site)."""
    low = (html or "").lower()
    return len(low) < 3000 and ('http-equiv="refresh"' in low or "location.replace(" in low)


def detect(html: str) -> dict[str, int]:
    low = (html or "").lower()
    return {k: int(any(m.lower() in low for m in marks)) for k, marks in MARKERS.items()}


def collect(ctx: Context) -> list[dict]:
    cfg = ctx.section("tracking")
    pause = float(cfg.get("sleep_seconds", 0.3))
    extra = cfg.get("extra_pages") or {}          # repo -> [relative paths]
    today = ctx.iso()
    rows: list[dict] = []
    checked = errors = 0
    for name, prod in sorted(ctx.catalog.items()):
        base = prod.get("pages_url")
        if not base:
            continue
        urls = [base] + [base.rstrip("/") + "/" + str(p).lstrip("/") for p in (extra.get(name) or [])]
        for url in urls:
            try:
                ctx.sleep(pause)
                html = ctx.http.get_text(url, allow_404=True)
            except Exception as exc:  # noqa: BLE001
                log.warning("tracking %s: %s", url, exc)
                errors += 1
                continue
            checked += 1
            if html is None:
                rows.append(row(today, NAME, name, "reachable", 0, dim=url))
                continue
            rows.append(row(today, NAME, name, "reachable", 1, dim=url))
            if is_redirect(html):
                rows.append(row(today, NAME, name, "redirect", 1, dim=url))
                continue
            for key, present in detect(html).items():
                rows.append(row(today, NAME, name, key, present, dim=url))
    if errors and not checked:
        raise RuntimeError("no GitHub Pages site could be fetched")
    return rows
