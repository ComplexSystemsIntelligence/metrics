"""GitHub public data: repository discovery, stars/forks/watchers/issues and
release-asset download counters (cumulative daily snapshots)."""
from __future__ import annotations

import re

from .common import Context, log, row

NAME = "github_public"
API = "https://api.github.com"

_SDIST_RE = re.compile(r"^[a-z0-9][a-z0-9_.\-]*-\d[\w.+!\-]*\.(tar\.gz|tgz|tar\.bz2|tar\.xz)$")


def classify_asset(filename: str) -> str:
    """Kind of a release asset from its file name."""
    n = (filename or "").lower().strip()
    if n.endswith(".whl"):
        return "wheel"
    if n.endswith(".epub"):
        return "book_epub"
    if n.endswith(".pdf"):
        return "book_pdf"
    if _SDIST_RE.match(n):
        return "sdist"
    return "other"


def gh_headers(token: str | None) -> dict:
    h = {"Accept": "application/vnd.github+json", "X-GitHub-Api-Version": "2022-11-28"}
    if token:
        h["Authorization"] = f"Bearer {token}"
    return h


def _paged(ctx: Context, url: str, headers: dict, params: dict | None = None, max_pages: int = 20):
    params = dict(params or {})
    params.setdefault("per_page", 100)
    for page in range(1, max_pages + 1):
        params["page"] = page
        data = ctx.http.get_json(url, params=dict(params), headers=headers)
        if not data:
            return
        yield from data
        if len(data) < params["per_page"]:
            return


def discover(ctx: Context) -> list[dict]:
    """List the owner's public, non-fork repositories plus configured extras."""
    gcfg = ctx.section("github")
    owner = ctx.owner
    kind = "orgs" if str(gcfg.get("owner_type", "user")).lower().startswith("org") else "users"
    exclude = {str(x).lower() for x in (gcfg.get("exclude") or [])}
    exclude.add("metrics")
    headers = gh_headers(ctx.secret("GITHUB_TOKEN"))
    repos: dict[str, dict] = {}
    for r in _paged(ctx, f"{API}/{kind}/{owner}/repos", headers, {"type": "owner", "sort": "full_name"}):
        if r.get("fork") and not gcfg.get("include_forks"):
            continue
        if r.get("private") or r["name"].lower() in exclude:
            continue
        repos[r["name"]] = _slim(r)
    for full in gcfg.get("extra_repos") or []:
        full = str(full).strip().strip("/")
        if "/" not in full:
            full = f"{owner}/{full}"
        name = full.split("/")[-1]
        if name in repos or name.lower() in exclude:
            continue
        try:
            r = ctx.http.get_json(f"{API}/repos/{full}", headers=headers, allow_404=True)
        except Exception as exc:  # noqa: BLE001
            log.warning("extra repo %s: %s", full, exc)
            continue
        if r:
            repos[name] = _slim(r)
    return sorted(repos.values(), key=lambda r: r["name"].lower())


def _slim(r: dict) -> dict:
    owner = (r.get("owner") or {}).get("login") or r.get("full_name", "/").split("/")[0]
    out = {
        "name": r["name"],
        "full_name": r.get("full_name") or f"{owner}/{r['name']}",
        "description": r.get("description") or "",
        "html_url": r.get("html_url") or f"https://github.com/{owner}/{r['name']}",
        "homepage": r.get("homepage") or "",
        "has_pages": bool(r.get("has_pages")),
        "topics": r.get("topics") or [],
        "language": r.get("language") or "",
        "archived": bool(r.get("archived")),
    }
    if out["has_pages"]:
        if r["name"].lower() == f"{owner.lower()}.github.io":
            out["pages_url"] = f"https://{owner.lower()}.github.io/"
        else:
            out["pages_url"] = f"https://{owner.lower()}.github.io/{r['name']}/"
    return out


def collect(ctx: Context) -> list[dict]:
    if not ctx.repos:
        raise RuntimeError("no repositories discovered")
    headers = gh_headers(ctx.secret("GITHUB_TOKEN"))
    today = ctx.iso()
    rows: list[dict] = []
    failures = 0
    for repo in ctx.repos:
        name, full = repo["name"], repo["full_name"]
        try:
            d = ctx.http.get_json(f"{API}/repos/{full}", headers=headers)
            rows += [
                row(today, NAME, name, "stars", d.get("stargazers_count", 0)),
                row(today, NAME, name, "forks", d.get("forks_count", 0)),
                row(today, NAME, name, "watchers", d.get("subscribers_count", d.get("watchers_count", 0))),
                row(today, NAME, name, "open_issues", d.get("open_issues_count", 0)),
            ]
            kinds: set[str] = set()
            for rel in _paged(ctx, f"{API}/repos/{full}/releases", headers, max_pages=5):
                if rel.get("draft"):
                    continue
                tag = rel.get("tag_name") or str(rel.get("id"))
                for a in rel.get("assets") or []:
                    kind = classify_asset(a.get("name", ""))
                    kinds.add(kind)
                    rows.append(row(today, NAME, name, f"downloads_{kind}",
                                    a.get("download_count", 0), dim=f"{tag}/{a.get('name')}"))
            p = ctx.product(name)
            p["asset_kinds"] = sorted(kinds)
            p["stars"] = d.get("stargazers_count", 0)
        except Exception as exc:  # noqa: BLE001 - one repo must not stop the rest
            failures += 1
            log.warning("github_public %s: %s", full, exc)
    if ctx.repos and failures == len(ctx.repos):
        raise RuntimeError("all repository requests failed")
    return rows
