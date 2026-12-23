import datetime as dt
import json

import requests

import build_dashboard as bd
import collect
from collectors import youtube
from collectors.common import HTTP
from fakes import SECRETS, build_sample
from test_collectors import csv_rows, run


def test_rows_paging_and_mapping(tmp_path, cfg):
    assert run(tmp_path, cfg)["youtube"]["status"] == "ok"
    rows = csv_rows(tmp_path, "youtube")
    assert {r["dim"]: r["value"] for r in rows if r["metric"] == "views"} == {
        "vidFuzzy": "500", "vidEq": "300", "vidEssay": "100"}  # both pages read, unlisted left out
    assert [r["value"] for r in rows if r["metric"] == "subscribers"] == ["120"]
    assert not any(r["dim"] == "vidEq" and r["metric"] == "comments" for r in rows)
    meta = json.loads((tmp_path / "youtube_videos.json").read_text())
    assert {k: v["product"] for k, v in meta.items()} == {"vidFuzzy": "fuzzyclust", "vidEq": "eqdisco", "vidEssay": ""}


def test_manual_mapping(tmp_path, cfg):
    cfg["youtube"]["video_map"] = {"vidEssay": "eqdisco", "vidFuzzy": None}
    run(tmp_path, cfg)
    meta = json.loads((tmp_path / "youtube_videos.json").read_text())
    assert meta["vidEssay"]["product"] == "eqdisco" and meta["vidFuzzy"]["product"] == ""


def test_match_product_needs_one_clear_product():
    cat = {"eqdisco": {}, "mvtsa": {}, "CSI": {}}
    both = "https://csi.github.io/eqdisco/ https://pypi.org/project/mvtsa/"
    assert youtube.match_product("Overview", both, cat, "CSI") == ""
    assert youtube.match_product("mvtsa: segments", both, cat, "CSI") == "mvtsa"
    assert youtube.match_product("premvtsa", "", cat, "CSI") == ""


def test_api_error_never_writes_the_key(tmp_path, cfg, monkeypatch):
    def refused(self, url, params=None, headers=None, timeout=None):
        r = requests.Response()
        r.status_code, r.reason = 403, "Forbidden"
        r.url = requests.Request("GET", url, params=params).prepare().url
        return r
    monkeypatch.setattr(requests.Session, "get", refused)
    status = collect.run(tmp_path, cfg, today=dt.date(2026, 12, 13), http=HTTP(), env=dict(SECRETS),
                         sleep=lambda s: None, only=["youtube"])
    assert status["youtube"]["status"] == "error" and "403" in status["youtube"]["message"]
    assert SECRETS["YOUTUBE_API_KEY"] not in (tmp_path / "last_run.json").read_text()


def test_dashboard(tmp_path, cfg):
    page = bd.build(tmp_path / "none", tmp_path / "a", cfg).read_text()
    assert 'id="videos"' not in page and "Video views" not in page  # hidden until connected
    run(tmp_path / "one", cfg)
    page = bd.build(tmp_path / "one", tmp_path / "b", cfg).read_text()
    assert page.count("after the second daily reading") == 2
    build_sample(tmp_path / "many", cfg, days=21)
    page = bd.build(tmp_path / "many", tmp_path / "c", cfg).read_text()
    assert 'id="ts-video"' in page and 'id="ts-subs"' in page and "MI &lt;és&gt; egyetem" in page
    m = bd.Model(tmp_path / "many", cfg)
    assert {p["item"]: p["video"] for p in m.products()}["fuzzyclust"] == 500
    before, after = bd.pip_per_day(m, "fuzzyclust", "2026-12-01")
    assert before > 0 and after > 0
    assert bd.pip_per_day(m, "fuzzyclust", "2026-12-11")[1] is None
