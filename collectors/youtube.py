"""Public YouTube statistics of the group's channel (daily snapshot).

The YouTube Data API only reports current lifetime counters, so the history is
built up here from consecutive daily snapshots. Every row uses the channel
handle as ``item``; the video id is in ``dim``. Titles, dates and the product a
video presents are kept in ``data/youtube_videos.json``, so a corrected mapping
never changes the stored counters.
"""
from __future__ import annotations

import json
import re

from .common import Context, SourceSkipped, norm_name, row

NAME = "youtube"
API = "https://www.googleapis.com/youtube/v3"
META = "youtube_videos.json"


def match_product(title: str, description: str, catalog: dict, owner: str) -> str:
    """Repository a video is about: product name in the title, else the only product linked."""
    names = {n: n for n in catalog if n.lower() != owner.lower() and not n.lower().endswith(".github.io")
             and catalog[n].get("type") != "record" and not n.startswith("zenodo-")}
    for n in list(names):
        if catalog[n].get("pypi"):
            names[catalog[n]["pypi"]] = n
    for alias in sorted(names, key=len, reverse=True):
        if re.search(rf"(?<![\w-]){re.escape(alias)}(?![\w-])", title or "", re.I):
            return names[alias]
    by_norm = {norm_name(a): n for a, n in names.items()}
    o = re.escape(owner)
    links = re.findall(rf"(?:github\.com/{o}|{o}\.github\.io|pypi\.org/project)/([\w.-]+)", description or "", re.I)
    found = {by_norm[norm_name(x)] for x in links if norm_name(x) in by_norm}
    return found.pop() if len(found) == 1 else ""


def _get(ctx: Context, path: str, key: str, **params):
    # The key travels in a header: request errors quote the URL, and their text is committed to last_run.json.
    return ctx.http.get_json(f"{API}/{path}", params=params, headers={"X-Goog-Api-Key": key},
                             allow_404=path == "playlistItems") or {}


def collect(ctx: Context) -> list[dict]:
    key = ctx.secret("YOUTUBE_API_KEY")
    if not key:
        raise SourceSkipped("YOUTUBE_API_KEY not set")
    cfg = ctx.section("youtube")
    handle = cfg.get("handle", "@abonyilab")
    found = _get(ctx, "channels", key, part="statistics,contentDetails", forHandle=handle).get("items") or []
    if not found:
        raise RuntimeError(f"channel {handle} not found")
    today, stats = ctx.iso(), found[0].get("statistics") or {}
    rows = [row(today, NAME, handle, "channel_videos", stats.get("videoCount", 0))]
    if not stats.get("hiddenSubscriberCount") and "subscriberCount" in stats:
        rows.append(row(today, NAME, handle, "subscribers", stats["subscriberCount"]))

    uploads = found[0]["contentDetails"]["relatedPlaylists"]["uploads"]
    ids: list[str] = []
    token = None
    while True:
        params = {"part": "contentDetails", "playlistId": uploads, "maxResults": 50}
        if token:
            params["pageToken"] = token
        page = _get(ctx, "playlistItems", key, **params)
        ids += [i["contentDetails"]["videoId"] for i in page.get("items") or []]
        token = page.get("nextPageToken")
        if not token:
            break

    path = ctx.data_dir / META
    try:
        meta = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        meta = {}
    manual = cfg.get("video_map") or {}
    public: set[str] = set()
    for i in range(0, len(ids), 50):
        data = _get(ctx, "videos", key, part="snippet,statistics,status", id=",".join(ids[i:i + 50]), maxResults=50)
        for v in data.get("items") or []:
            if (v.get("status") or {}).get("privacyStatus") != "public":
                continue
            vid, sn, st = v["id"], v.get("snippet") or {}, v.get("statistics") or {}
            public.add(vid)
            for metric, field in (("views", "viewCount"), ("likes", "likeCount"), ("comments", "commentCount")):
                if field in st:  # likes and comments can be switched off per video
                    rows.append(row(today, NAME, handle, metric, st[field], dim=vid))
            product = manual[vid] or "" if vid in manual else match_product(
                sn.get("title", ""), sn.get("description", ""), ctx.catalog, ctx.owner)
            meta[vid] = {"title": sn.get("title", vid), "published": sn.get("publishedAt", "")[:10], "product": product}
    for vid, m in meta.items():
        m["public"] = vid in public
    path.write_text(json.dumps(meta, indent=1, sort_keys=True, ensure_ascii=False) + "\n", encoding="utf-8")
    return rows
