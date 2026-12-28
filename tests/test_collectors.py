import datetime as dt
import json

import pytest

import collect
import storage
from collectors import common, ga4, goatcounter, search_console, zenodo
from collectors.common import HTTP
from fakes import ANCHOR, SECRETS, FakeGoogle, FakeHTTP, load


def run(tmp_path, cfg, env=None, http=None, google=None, only=None):
    return collect.run(tmp_path, cfg, today=ANCHOR, http=http or FakeHTTP(),
                       env=dict(SECRETS) if env is None else env,
                       google_factory=google if google is not None else FakeGoogle(), sleep=lambda s: None, only=only)


def csv_rows(tmp_path, source):
    return storage.read_rows(tmp_path / f"{source}.csv")


def test_full_run_with_all_sources(tmp_path, cfg):
    status = run(tmp_path, cfg)
    for src in ["github_public", "github_traffic", "pypi", "conda", "zenodo", "goatcounter", "ga4", "search_console"]:
        assert status[src]["status"] == "ok", (src, status[src])
        assert (tmp_path / f"{src}.csv").exists()
    assert status["discovery"]["repos"] == 7
    last = json.loads((tmp_path / "last_run.json").read_text())
    assert last["pypi"]["status"] == "ok"


def test_discovery_excludes_forks_and_metrics(tmp_path, cfg):
    run(tmp_path, cfg, only=["github_public"])
    cat = json.loads((tmp_path / "catalog.json").read_text())
    assert "scikit-learn" not in cat and "staged-recipes" not in cat and "metrics" not in cat
    assert cat["ComplexSystemsIntelligence.github.io"]["type"] == "portal"
    assert cat["adatbanyaszat"]["type"] == "book"
    assert cat["adatbanyaszat"]["pages_url"] == "https://complexsystemsintelligence.github.io/adatbanyaszat/"


def test_github_public_rows(tmp_path, cfg):
    run(tmp_path, cfg, only=["github_public"])
    rows = csv_rows(tmp_path, "github_public")
    stars = {r["item"]: int(r["value"]) for r in rows if r["metric"] == "stars"}
    assert stars["fuzzyclust"] == 7
    watchers = {r["item"]: r["value"] for r in rows if r["metric"] == "watchers"}
    assert "fuzzyclust" in watchers
    pdf = {r["dim"]: int(r["value"]) for r in rows if r["metric"] == "downloads_book_pdf" and r["item"] == "fuzzyclust"}
    assert pdf == {"v1.0/fuzzyclust-1.0-book.pdf": 214, "v0.9/fuzzyclust-0.9-book.pdf": 96}
    kinds = {r["metric"] for r in rows if r["item"] == "fuzzyclust"}
    assert {"downloads_wheel", "downloads_sdist", "downloads_book_epub"} <= kinds
    # draft releases are ignored
    assert not any("draft" in r["dim"] for r in rows)


def test_types_inferred(tmp_path, cfg):
    run(tmp_path, cfg)
    cat = json.loads((tmp_path / "catalog.json").read_text())
    assert cat["fuzzyclust"]["type"] == "package" and cat["fuzzyclust"]["pypi"] == "fuzzyclust"
    assert cat["fuzzyclust"]["conda"] == "fuzzyclust"
    assert cat["rendszermernokseg"]["type"] == "book"
    assert cat["zenodo-17000400"]["type"] == "record"


def test_config_type_override(tmp_path, cfg):
    cfg["products"]["types"] = {"vibe-coding": "package"}
    run(tmp_path, cfg, only=["github_public"])
    cat = json.loads((tmp_path / "catalog.json").read_text())
    assert cat["vibe-coding"]["type"] == "package"


def test_traffic_upsert_overlapping_windows(tmp_path, cfg):
    run(tmp_path, cfg, only=["github_traffic"])
    first = csv_rows(tmp_path, "github_traffic")
    # next day: windows overlap by 14 days -> only one new day per repo
    collect.run(tmp_path, cfg, today=ANCHOR + dt.timedelta(days=1), http=FakeHTTP(1), env=dict(SECRETS),
                google_factory=FakeGoogle(1), sleep=lambda s: None, only=["github_traffic"])
    second = csv_rows(tmp_path, "github_traffic")
    views1 = {(r["date"], r["item"]) for r in first if r["metric"] == "views"}
    views2 = {(r["date"], r["item"]) for r in second if r["metric"] == "views"}
    repos = {i for _, i in views1}
    assert len(views2) == len(views1) + len(repos)
    refs = [r for r in second if r["metric"] == "referrer_14d_views"]
    assert {r["date"] for r in refs} == {ANCHOR.isoformat(), (ANCHOR + dt.timedelta(days=1)).isoformat()}


def test_pypi_backfill_and_cache(tmp_path, cfg):
    http = FakeHTTP()
    run(tmp_path, cfg, http=http, only=["github_public", "pypi"])
    rows = csv_rows(tmp_path, "pypi")
    by_item = {}
    for r in rows:
        by_item.setdefault(r["item"], 0)
        by_item[r["item"]] += 1
    assert by_item == {"fuzzyclust": 180, "eqdisco": 90, "mvtsa": 40}
    cache = json.loads((tmp_path / "cache" / "pypi_exists.json").read_text())
    assert cache["fuzzyclust"]["exists"] is True and cache["adatbanyaszat"]["exists"] is False
    http2 = FakeHTTP()
    run(tmp_path, cfg, http=http2, only=["github_public", "pypi"])
    assert not any("pypi.org/pypi" in u for u, _ in http2.calls), "existence check should be cached"
    assert all(p.get("mirrors") == "false" for u, p in http2.calls if "pypistats" in u)


def test_zenodo_mapping_and_stats(tmp_path, cfg):
    run(tmp_path, cfg, only=["github_public", "zenodo"])
    rows = csv_rows(tmp_path, "zenodo")
    items = {r["item"] for r in rows}
    assert {"fuzzyclust", "adatbanyaszat", "eqdisco", "zenodo-17000400"} == items
    eq = {r["metric"]: r["value"] for r in rows if r["item"] == "eqdisco"}
    assert eq["version_downloads"] == "25" and eq["downloads"] == "21"
    meta = json.loads((tmp_path / "zenodo_records.json").read_text())
    assert meta["17000100"]["conceptdoi"] == "10.5281/zenodo.17000100"


def test_zenodo_flatten_shapes():
    assert zenodo.flatten_stats({"views": 3, "version_views": 5}) == {"views": 3, "version_views": 5}
    nested = zenodo.flatten_stats({"this_version": {"views": 1, "downloads": 2}, "all_versions": {"views": 4, "downloads": 6}})
    assert nested == {"views": 1, "downloads": 2, "version_views": 4, "version_downloads": 6}


def test_goatcounter_path_mapping(tmp_path, cfg):
    run(tmp_path, cfg, only=["github_public", "goatcounter"])
    rows = csv_rows(tmp_path, "goatcounter")
    visits = {r["dim"]: r["item"] for r in rows if r["metric"] == "visits"}
    assert visits["/adatbanyaszat/klaszterezes.html"] == "adatbanyaszat"
    assert visits["/"] == "ComplexSystemsIntelligence.github.io"
    assert "download-pdf" not in visits  # events are skipped
    assert {r["date"] for r in rows if r["metric"] == "visits"} == {"2026-12-11", "2026-12-12", "2026-12-13"}
    assert any(r["metric"] == "referrer_visits" and r["dim"] == "google.com" for r in rows)
    assert goatcounter.map_path("/old/x.html", ["new"], {"/old/": "new"}, "portal") == "new"
    assert goatcounter.base_url("abonyilab") == "https://abonyilab.goatcounter.com/api/v0"
    assert goatcounter.base_url("stats.example.org") == "https://stats.example.org/api/v0"


def test_ga4_parse(tmp_path, cfg):
    run(tmp_path, cfg, only=["ga4"])
    rows = csv_rows(tmp_path, "ga4")
    metrics = {r["metric"] for r in rows}
    assert {"active_users", "pageviews", "sessions", "page_views", "page_users", "source_sessions",
            "country_users", "event_click", "event_file_download"} <= metrics
    assert all(len(r["date"]) == 10 and r["date"][4] == "-" for r in rows)
    assert all(r["item"] == "abonyilab.com" for r in rows)


def test_ga4_parser_handles_missing_headers():
    resp = {"rows": [{"dimensionValues": [{"value": "20261201"}], "metricValues": [{"value": "4"}]}]}
    out = ga4.parse_report(resp, ["date"], {"activeUsers": "active_users"}, "site")
    assert out == [{"date": "2026-12-01", "source": "ga4", "item": "site", "dim": "", "metric": "active_users", "value": "4"}]


def test_ga4_property_from_env(tmp_path, cfg):
    g = FakeGoogle()
    env = dict(SECRETS, GA4_PROPERTY_ID="123")
    run(tmp_path, cfg, env=env, google=g, only=["ga4"])
    assert {p for p, _ in g.requests} == {"123"}
    run(tmp_path, cfg, google=(g2 := FakeGoogle()), only=["ga4"])
    assert {p for p, _ in g2.requests} == {"439259975"}


def test_search_console(tmp_path, cfg):
    g = FakeGoogle()
    run(tmp_path, cfg, google=g, only=["search_console"])
    rows = csv_rows(tmp_path, "search_console")
    assert {"query_clicks", "query_impressions", "query_position", "page_clicks", "clicks"} <= {r["metric"] for r in rows}
    assert {s for s, _ in g.requests} == {"sc-domain:abonyilab.com", "https://complexsystemsintelligence.github.io/"}
    assert search_console.parse_rows({"rows": [{"keys": ["2026-12-01", "q"], "clicks": 1}]}, "query_", "x")[0]["metric"] == "query_clicks"


def test_missing_secrets_are_skipped(tmp_path, cfg):
    status = collect.run(tmp_path, cfg, today=ANCHOR, http=FakeHTTP(), env={}, sleep=lambda s: None)
    for src in ["github_traffic", "goatcounter", "ga4", "search_console"]:
        assert status[src]["status"] == "skipped", src
    assert status["github_public"]["status"] == "ok"
    assert status["pypi"]["status"] == "ok"


def test_failing_sources_do_not_stop_the_run(tmp_path, cfg):
    status = run(tmp_path, cfg, http=FakeHTTP(fail={"traffic", "zenodo", "goatcounter"}), google=FakeGoogle(fail=True))
    for src in ["github_traffic", "zenodo", "goatcounter", "ga4", "search_console"]:
        assert status[src]["status"] == "error", src
    assert status["pypi"]["status"] == "ok" and status["conda"]["status"] == "ok"


def test_discovery_failure_falls_back_to_previous_catalog(tmp_path, cfg):
    run(tmp_path, cfg)
    status = run(tmp_path, cfg, http=FakeHTTP(fail={"github"}))
    assert status["discovery"]["status"].startswith("error")
    assert status["discovery"]["repos"] == 7
    assert status["pypi"]["status"] == "ok"


def test_total_network_failure_exits_zero(tmp_path, cfg, monkeypatch):
    monkeypatch.setattr(collect, "HTTP", lambda: FakeHTTP(fail={"all"}))
    monkeypatch.setenv("GOOGLE_SA_JSON", "not json")
    for k in ("GH_TRAFFIC_TOKEN", "GOATCOUNTER_SITE", "GOATCOUNTER_TOKEN"):
        monkeypatch.delenv(k, raising=False)
    assert collect.main(["--data-dir", str(tmp_path)]) == 0
    status = json.loads((tmp_path / "last_run.json").read_text())
    assert status["ga4"]["status"] == "error"
    assert status["github_public"]["status"] in ("ok", "error")


def test_goatcounter_days_follow_the_account_time_zone():
    assert goatcounter.day_start("2026-12-28", "Europe/Budapest") == "2026-12-27T23:00:00Z"
    assert goatcounter.day_end("2026-12-28", "Europe/Budapest") == "2026-12-28T22:59:59Z"
    assert goatcounter.day_start("2026-07-01", "Europe/Budapest") == "2026-06-30T22:00:00Z"     # summer time
    assert goatcounter.day_start("2026-12-28") == "2026-12-28T00:00:00Z"


def test_partial_run_keeps_catalog_and_other_sources(tmp_path, cfg):
    run(tmp_path, cfg)
    catalog, pypi = (tmp_path / "catalog.json").read_text(), (tmp_path / "pypi.csv").read_text()
    full = json.loads((tmp_path / "last_run.json").read_text())
    status = run(tmp_path, cfg, only=["goatcounter"])
    assert status["goatcounter"]["status"] == "ok" and "pypi" not in status
    assert (tmp_path / "catalog.json").read_text() == catalog and (tmp_path / "pypi.csv").read_text() == pypi
    last = json.loads((tmp_path / "last_run.json").read_text())
    assert last["pypi"] == full["pypi"] and last["_run"]["date"] == full["_run"]["date"] and last["_run"]["partial"]


@pytest.mark.parametrize("last, now, full", [
    (None, "2026-12-28T09:17", True),                # never collected
    ("2026-12-27", "2026-12-28T01:17", False),       # before the daily collection is due
    ("2026-12-27", "2026-12-28T03:17", True),
    ("2026-12-27", "2026-12-28T10:40", True),        # GitHub started the morning runs late
    ("2026-12-28", "2026-12-28T11:17", False),
    ("2026-12-26", "2026-12-28T01:17", True),        # a whole day was missed
])
def test_sources_due(last, now, full):
    due = collect.sources_due({"_run": {"date": last}} if last else {}, dt.datetime.fromisoformat(now))
    assert due == (None if full else ["goatcounter"])


class _Resp:
    def __init__(self, code, payload=None, headers=None):
        self.status_code = code
        self._payload = payload
        self.headers = headers or {}
        self.content = b"x" if payload is not None else b""

    def json(self):
        return self._payload

    def raise_for_status(self):
        if self.status_code >= 400:
            raise RuntimeError(self.status_code)


def test_http_retries_on_429(monkeypatch):
    http = HTTP(max_retries=3, backoff=0.01)
    seq = [_Resp(429, headers={"Retry-After": "0"}), _Resp(503), _Resp(200, {"ok": True})]
    monkeypatch.setattr(http.session, "get", lambda *a, **k: seq.pop(0))
    monkeypatch.setattr(common.time, "sleep", lambda s: None)
    assert http.get_json("https://pypistats.org/x") == {"ok": True}


def test_http_404_allowed(monkeypatch):
    http = HTTP()
    monkeypatch.setattr(http.session, "get", lambda *a, **k: _Resp(404))
    assert http.get_json("https://api.anaconda.org/package/conda-forge/nope", allow_404=True) is None


def test_fixtures_are_valid_json():
    for name in ["github_user_repos.json", "zenodo_records.json", "ga4_events.json", "gsc_query.json"]:
        assert load(name)


def test_ga4_request_and_response_with_client_library():
    """The REST-shaped bodies are accepted by the real client types (skipped if not installed)."""
    pytest.importorskip("google.analytics.data_v1beta")
    from google.analytics.data_v1beta.types import RunReportRequest, RunReportResponse
    from collectors.google_api import camelize
    for _, dims, metric_map, flt in ga4.REPORTS:
        body = {"dateRanges": [{"startDate": "2026-12-11", "endDate": "2026-12-13"}],
                "dimensions": [{"name": d} for d in dims], "metrics": [{"name": m} for m in metric_map],
                "property": "properties/439259975"}
        if flt:
            body["dimensionFilter"] = flt
        RunReportRequest.from_json(json.dumps(body))
    resp = RunReportResponse.from_json(json.dumps(load("ga4_pages.json")), ignore_unknown_fields=True)
    rows = ga4.parse_report(camelize(RunReportResponse.to_dict(resp)), ["date", "pagePath"],
                            {"screenPageViews": "page_views", "activeUsers": "page_users"}, "abonyilab.com")
    assert rows and rows[0]["metric"] == "page_views" and rows[0]["date"].startswith("2026-12-")


def test_pypi_foreign_name_is_skipped(tmp_path, cfg):
    # a stale catalog that still maps vibe-coding to PyPI must be corrected
    (tmp_path / "catalog.json").write_text(json.dumps({"vibe-coding": {"name": "vibe-coding", "pypi": "vibe-coding"}}))
    run(tmp_path, cfg, only=["github_public", "pypi"])
    cache = json.loads((tmp_path / "cache" / "pypi_exists.json").read_text())
    assert cache["vibe-coding"] == {"exists": True, "owned": False, "checked": ANCHOR.isoformat()}
    assert cache["fuzzyclust"]["owned"] is True
    catalog = json.loads((tmp_path / "catalog.json").read_text())
    assert "pypi" not in catalog["vibe-coding"] and catalog["vibe-coding"]["type"] != "package"
    assert not any(r["item"] == "vibe-coding" for r in csv_rows(tmp_path, "pypi"))


def test_pypi_old_cache_and_missing_are_rechecked(tmp_path, cfg):
    (tmp_path / "cache").mkdir(parents=True)
    old = {"fuzzyclust": {"exists": True, "checked": ANCHOR.isoformat()},          # no "owned" yet
           "adatbanyaszat": {"exists": False, "owned": False,
                             "checked": (ANCHOR - dt.timedelta(days=1)).isoformat()}}
    (tmp_path / "cache" / "pypi_exists.json").write_text(json.dumps(old))
    http = FakeHTTP()
    run(tmp_path, cfg, http=http, only=["github_public", "pypi"])
    checked = {u.rsplit("/", 2)[-2] for u, _ in http.calls if "pypi.org/pypi" in u}
    assert {"fuzzyclust", "adatbanyaszat"} <= checked


def test_pypi_is_ours():
    from collectors.pypi import DEFAULT_MARKERS, is_ours
    assert is_ours({"author_email": "János Abonyi <janos@abonyilab.com>"}, DEFAULT_MARKERS)
    assert is_ours({"project_urls": {"Docs": "https://complexsystemsintelligence.github.io/biclustkit/"}}, DEFAULT_MARKERS)
    assert not is_ours({"author_email": "kxy 907250734@qq.com",
                        "project_urls": {"Homepage": "https://github.com/770120041/DataMiningWebsite"}}, DEFAULT_MARKERS)


def test_tracking_coverage(tmp_path, cfg):
    run(tmp_path, cfg, only=["github_public", "tracking"])
    rows = csv_rows(tmp_path, "tracking")
    gc = {r["item"]: r["value"] for r in rows if r["metric"] == "goatcounter"}
    assert gc["eqdisco"] == "0" and gc["fuzzyclust"] == "1"
    assert all(r["date"] == ANCHOR.isoformat() for r in rows)


def test_tracking_redirect():
    from collectors.tracking import is_redirect
    assert is_redirect('<html><head><meta http-equiv="refresh" content="0; url=/x/"></head></html>')
    assert not is_redirect("<html><head><script src='//gc.zgo.at/count.js'></script></head></html>")


def test_goatcounter_external_site(tmp_path, cfg):
    run(tmp_path, cfg, only=["github_public", "goatcounter"])
    rows = csv_rows(tmp_path, "goatcounter")
    site = "macroscope.abonyilab.com"
    assert {r["dim"] for r in rows if r["item"] == site and r["metric"] == "visits"} == {
        "/macroscope/hu", "/macroscope/en/orszag/HU"}
    refs = {(r["date"], r["dim"]): int(r["value"]) for r in rows
            if r["item"] == site and r["metric"] == "referrer_visits"}
    assert refs[("2026-12-12", "facebook.com")] == 6 and refs[("2026-12-12", "(direct)")] == 2
    sites = cfg["goatcounter"]["sites"]
    assert goatcounter.site_of("/macroscope", sites) == site
    assert goatcounter.site_of("/macroscopes/x", sites) is None


def test_goatcounter_pagination_and_transient_404(tmp_path, cfg):
    class Paged(FakeHTTP):
        failed = False

        def get_json(self, url, params=None, headers=None, allow_404=False):
            if url.endswith("/stats/hits"):
                if not self.failed:
                    self.failed = True
                    raise RuntimeError("404 Client Error: Not Found")
                skip = {int(i) for i in str((params or {}).get("exclude_paths", "")).split(",") if i}
                left = [i for i in range(1, 251) if i not in skip]
                return {"more": len(left) > 100, "hits": [
                    {"path_id": i, "path": f"/p{i}", "stats": [{"day": "2026-12-13", "daily": 1}]} for i in left[:100]]}
            return super().get_json(url, params=params, headers=headers, allow_404=allow_404)

    status = run(tmp_path, cfg, http=Paged(), only=["github_public", "goatcounter"])
    assert status["goatcounter"]["status"] == "ok"
    rows = csv_rows(tmp_path, "goatcounter")
    assert len({r["dim"] for r in rows if r["metric"] == "visits"}) == 250
