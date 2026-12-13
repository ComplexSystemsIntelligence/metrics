"""Zenodo record statistics (views/downloads, cumulative daily snapshot).

Records are found with the configured search query. Each record is mapped to
a repository via a GitHub URL in related_identifiers, falling back to the
repository name appearing in the title. The concept record id is used as
the stable key so a new version keeps the same series.
"""
from __future__ import annotations

import json
import re

from .common import Context, log, row

NAME = "zenodo"
PAGE = 25  # Zenodo rejects larger pages for anonymous requests
API = "https://zenodo.org/api/records"
STAT_KEYS = ("views", "unique_views", "downloads", "unique_downloads", "volume")


def flatten_stats(stats: dict) -> dict:
    """Support both the legacy flat shape and the InvenioRDM nested shape."""
    if not stats:
        return {}
    out: dict[str, float] = {}
    if "this_version" in stats or "all_versions" in stats:
        for k in STAT_KEYS:
            if k in (stats.get("this_version") or {}):
                out[k] = stats["this_version"][k]
            if k in (stats.get("all_versions") or {}):
                out[f"version_{k}"] = stats["all_versions"][k]
        return out
    for k, v in stats.items():
        if isinstance(v, (int, float)):
            out[k] = v
    return out


def match_repo(rec: dict, owner: str, repo_names: list[str]) -> str | None:
    md = rec.get("metadata") or {}
    lowered = {n.lower(): n for n in repo_names}
    pat = re.compile(rf"github\.com/{re.escape(owner.lower())}/([A-Za-z0-9_.\-]+)")
    for rid in md.get("related_identifiers") or []:
        m = pat.search(str(rid.get("identifier", "")).lower())
        if m:
            name = m.group(1).removesuffix(".git")
            if name in lowered:
                return lowered[name]
    title = (md.get("title") or rec.get("title") or "").lower()
    for n in sorted(lowered, key=len, reverse=True):
        if re.search(rf"(?<![a-z0-9]){re.escape(n)}(?![a-z0-9])", title):
            return lowered[n]
    return None


def collect(ctx: Context) -> list[dict]:
    cfg = ctx.section("zenodo")
    queries = [cfg.get("query") or ctx.owner] + list(cfg.get("extra_queries") or [])
    pause = float(cfg.get("sleep_seconds", 1.0))
    seen: dict[str, dict] = {}
    for q in queries:
        page = 1
        while page <= 40:
            data = ctx.http.get_json(API, params={"q": q, "size": PAGE, "all_versions": "false", "page": page})
            hits = ((data or {}).get("hits") or {}).get("hits") or []
            for rec in hits:
                key = str(rec.get("conceptrecid") or rec.get("id"))
                seen[key] = rec
            total = ((data or {}).get("hits") or {}).get("total") or 0
            if isinstance(total, dict):
                total = total.get("value", 0)
            if len(hits) < PAGE or page * PAGE >= int(total):
                break
            page += 1
            ctx.sleep(pause)
    today = ctx.iso()
    rows: list[dict] = []
    meta: dict[str, dict] = {}
    names = ctx.repo_names()
    for key, rec in sorted(seen.items()):
        md = rec.get("metadata") or {}
        repo = match_repo(rec, ctx.owner, names)
        item = repo or f"zenodo-{key}"
        for metric, value in sorted(flatten_stats(rec.get("stats") or {}).items()):
            rows.append(row(today, NAME, item, metric, value, dim=key))
        info = {
            "title": md.get("title") or rec.get("title") or "",
            "doi": rec.get("doi") or md.get("doi") or "",
            "conceptdoi": rec.get("conceptdoi") or "",
            "record_id": rec.get("id"),
            "url": (rec.get("links") or {}).get("html") or f"https://zenodo.org/records/{rec.get('id')}",
            "resource_type": (md.get("resource_type") or {}).get("type", ""),
            "item": item,
            "last_seen": today,
        }
        meta[key] = info
        p = ctx.product(item)
        p.setdefault("zenodo", [])
        if key not in p["zenodo"]:
            p["zenodo"].append(key)
        if not repo:
            p.setdefault("label", info["title"])
            p.setdefault("type", "record")
    if meta:
        path = ctx.data_dir / "zenodo_records.json"
        try:
            old = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            old = {}
        old.update(meta)
        path.write_text(json.dumps(old, indent=1, sort_keys=True, ensure_ascii=False) + "\n", encoding="utf-8")
    if not seen:
        log.info("zenodo: no records matched %r", queries)
    return rows
