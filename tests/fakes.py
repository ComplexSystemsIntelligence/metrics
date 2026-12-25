"""Offline stand-ins for the HTTP and Google clients, driven by JSON fixtures.

``FakeHTTP(delta_days, growth)`` serves the fixtures with every date shifted
by ``delta_days`` and cumulative counters multiplied by ``growth``; daily
counts get a deterministic per-date variation. This lets tests (and the
preview script) simulate many consecutive daily runs without a network.
"""
from __future__ import annotations

import copy
import datetime as dt
import hashlib
import json
import re
from pathlib import Path
from urllib.parse import urlparse

FIXTURES = Path(__file__).resolve().parent / "fixtures"
ANCHOR = dt.date(2026, 12, 13)  # "today" in the fixture files

SECRETS = {
    "GITHUB_TOKEN": "test-token",
    "GH_TRAFFIC_TOKEN": "test-traffic-token",
    "GOATCOUNTER_SITE": "example",
    "GOATCOUNTER_TOKEN": "test-gc-token",
    "GOOGLE_SA_JSON": "{}",
    "YOUTUBE_API_KEY": "test-youtube-key",
}

_DATE = re.compile(r"^(\d{4})-(\d{2})-(\d{2})(.*)$")
_GADATE = re.compile(r"^(20\d{2})(\d{2})(\d{2})$")
DAILY_KEYS = {"count", "uniques", "daily", "downloads", "clicks", "impressions"}
CUM_KEYS = {"download_count", "ndownloads", "stargazers_count", "views", "unique_views", "downloads",
            "unique_downloads", "version_views", "version_unique_views", "version_downloads",
            "version_unique_downloads"}


def load(name: str):
    return json.loads((FIXTURES / name).read_text(encoding="utf-8"))


class FakeResponseError(Exception):
    pass


def _shift(s: str, delta: int) -> str:
    m = _DATE.match(s)
    if m:
        try:
            d = dt.date(int(m[1]), int(m[2]), int(m[3])) + dt.timedelta(days=delta)
            return d.isoformat() + m[4]
        except ValueError:
            return s
    m = _GADATE.match(s)
    if m:
        try:
            d = dt.date(int(m[1]), int(m[2]), int(m[3])) + dt.timedelta(days=delta)
            return d.strftime("%Y%m%d")
        except ValueError:
            return s
    return s


def _factor(date_str: str) -> float:
    s = date_str[:10] if "-" in date_str else f"{date_str[:4]}-{date_str[4:6]}-{date_str[6:8]}"
    try:
        d = dt.date.fromisoformat(s)
    except ValueError:
        return 1.0
    h = int(hashlib.md5(s.encode()).hexdigest()[:6], 16) / 0xFFFFFF
    weekend = 0.6 if d.weekday() >= 5 else 1.0
    trend = 1 + 0.004 * (d - ANCHOR).days
    return max(0.1, (0.7 + 0.6 * h) * weekend * trend)


def transform(obj, delta: int = 0, mode: str = "none", growth: float = 1.0):
    """Shift dates; vary daily counts ('daily') or scale counters ('cum')."""

    def walk(o, cur):
        if isinstance(o, dict):
            here = cur
            for k in ("timestamp", "date", "day"):
                if isinstance(o.get(k), str):
                    here = _shift(o[k], delta)
            if isinstance(o.get("keys"), list) and o["keys"]:
                here = _shift(str(o["keys"][0]), delta)
            if isinstance(o.get("dimensionValues"), list) and o["dimensionValues"]:
                here = _shift(str(o["dimensionValues"][0].get("value", "")), delta)
            out = {}
            for k, v in o.items():
                num = isinstance(v, (int, float)) and not isinstance(v, bool)
                if mode == "daily" and here and num and k in DAILY_KEYS:
                    out[k] = int(round(v * _factor(here)))
                elif mode == "cum" and num and k in CUM_KEYS:
                    out[k] = int(round(v * growth))
                elif mode == "daily" and here and k == "metricValues":
                    out[k] = [{**mv, "value": str(int(round(float(mv["value"]) * _factor(here))))} for mv in v]
                else:
                    out[k] = walk(v, here)
            return out
        if isinstance(o, list):
            return [walk(x, cur) for x in o]
        if isinstance(o, str):
            return _shift(o, delta)
        return o

    return walk(copy.deepcopy(obj), None)


class FakeHTTP:
    def __init__(self, delta_days: int = 0, growth: float = 1.0, fail: set[str] | None = None):
        self.delta = delta_days
        self.growth = growth
        self.fail = fail or set()
        self.calls: list[tuple[str, dict | None]] = []

    def _maybe_fail(self, key: str):
        if key in self.fail or "all" in self.fail:
            raise FakeResponseError(f"simulated failure for {key}")

    def get_json(self, url, params=None, headers=None, allow_404=False):
        self.calls.append((url, dict(params or {})))
        u = urlparse(url)
        path = u.path
        page = int((params or {}).get("page", 1))
        d, g = self.delta, self.growth

        if u.netloc == "api.github.com":
            self._maybe_fail("github")
            if re.fullmatch(r"/(users|orgs)/[^/]+/repos", path):
                return load("github_user_repos.json") if page == 1 else []
            m = re.fullmatch(r"/repos/[^/]+/([^/]+)(/.*)?", path)
            if m:
                name, rest = m[1], m[2] or ""
                if rest == "":
                    det = load("github_repo_details.json").get(name)
                    if det is None:
                        if allow_404:
                            return None
                        raise FakeResponseError("404")
                    return transform(det, d, "cum", g)
                if rest == "/releases":
                    return transform(load("github_releases.json").get(name, []), d, "cum", g) if page == 1 else []
                if rest.startswith("/traffic"):
                    self._maybe_fail("traffic")
                    key = rest.split("/")[-1]
                    fx = {"views": "github_traffic_views.json", "clones": "github_traffic_clones.json",
                          "referrers": "github_traffic_referrers.json", "paths": "github_traffic_paths.json"}[key]
                    default = {"count": 0, "uniques": 0, key: []} if key in ("views", "clones") else []
                    return transform(load(fx).get(name, default), d, "daily")
        if u.netloc == "pypi.org":
            self._maybe_fail("pypi")
            name = path.split("/")[2]
            data = load("pypi_project.json").get(name)
            if data is None and allow_404:
                return None
            return data
        if u.netloc == "pypistats.org":
            self._maybe_fail("pypistats")
            name = path.split("/")[3]
            return transform(load("pypistats_overall.json").get(name, {"data": []}), d, "daily")
        if u.netloc == "api.anaconda.org":
            self._maybe_fail("conda")
            name = path.rstrip("/").split("/")[-1]
            data = load("anaconda_package.json").get(name)
            if data is None and allow_404:
                return None
            return transform(data, d, "cum", g)
        if u.netloc == "zenodo.org":
            self._maybe_fail("zenodo")
            return transform(load("zenodo_records.json"), d, "cum", g) if page == 1 else {"hits": {"hits": [], "total": 0}}
        if u.netloc == "www.googleapis.com" and path.startswith("/youtube/v3/"):
            self._maybe_fail("youtube")
            assert headers == {"X-Goog-Api-Key": "test-youtube-key"} and "key" not in params
            data = load("youtube.json")[path.rsplit("/", 1)[-1]]
            if path.endswith("/playlistItems"):
                return data[1 if params.get("pageToken") else 0]
            for i in data["items"]:
                for k in i.get("statistics", {}):
                    if k in ("viewCount", "subscriberCount"):
                        i["statistics"][k] = str(int(int(i["statistics"][k]) * g))
            return data
        if u.netloc.endswith("goatcounter.com"):
            self._maybe_fail("goatcounter")
            if path.endswith("/stats/hits"):
                return transform(load("goatcounter_hits.json"), d, "daily")
            if "/stats/hits/" in path:
                return {"refs": [{"name": "facebook.com", "count": 3}, {"name": "", "count": 1}], "more": False}
            if path.endswith("/stats/toprefs"):
                day = (params or {}).get("start", "")
                data = load("goatcounter_toprefs.json")
                f = _factor(day) if day else 1.0
                for s in data["stats"]:
                    s["count"] = int(round(s["count"] / 3 * f))
                return data
        raise FakeResponseError(f"unexpected URL {url}")


    def get_text(self, url, headers=None, allow_404=False):
        self.calls.append((url, {}))
        self._maybe_fail("pages")
        u = urlparse(url)
        if u.netloc.endswith("github.io"):
            seg = u.path.strip("/").split("/")[0] if u.path.strip("/") else ""
            if seg == "eqdisco":
                return "<html><head><title>eqdisco</title></head><body></body></html>"
            return ('<html><head><script data-goatcounter="https://example.goatcounter.com/count" async '
                    'src="//gc.zgo.at/count.js"></script></head><body></body></html>')
        if allow_404:
            return None
        raise FakeResponseError(f"unexpected URL {url}")


class FakeGoogle:
    def __init__(self, delta_days: int = 0, fail: bool = False):
        self.delta = delta_days
        self.fail = fail
        self.requests: list = []

    def run_report(self, property_id, body):
        self.requests.append((property_id, body))
        if self.fail:
            raise FakeResponseError("ga4 down")
        dims = [x["name"] for x in body["dimensions"]]
        name = {"pagePath": "ga4_pages", "sessionSource": "ga4_sources", "country": "ga4_countries",
                "eventName": "ga4_events"}.get(dims[1] if len(dims) > 1 else "", "ga4_totals")
        return transform(load(f"{name}.json"), self.delta, "daily")

    def gsc_query(self, site_url, body):
        self.requests.append((site_url, body))
        if self.fail:
            raise FakeResponseError("gsc down")
        dims = body["dimensions"]
        name = {"query": "gsc_query", "page": "gsc_page"}.get(dims[1] if len(dims) > 1 else "", "gsc_totals")
        if body.get("startRow", 0) > 0:
            return {"rows": []}
        return transform(load(f"{name}.json"), self.delta, "daily")


def build_sample(data_dir: Path, cfg: dict, days: int = 35, end: dt.date = ANCHOR) -> None:
    """Simulate ``days`` consecutive daily runs ending at ``end`` (fixture data only)."""
    import collect

    for i in range(days):
        today = end - dt.timedelta(days=days - 1 - i)
        delta = (today - ANCHOR).days
        growth = 1 - 0.012 * (days - 1 - i)
        collect.run(data_dir, cfg, today=today, http=FakeHTTP(delta, growth), env=dict(SECRETS),
                    google_factory=FakeGoogle(delta), sleep=lambda s: None)
