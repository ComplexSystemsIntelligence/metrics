import datetime as dt
import re

import pandas as pd
import pytest

import build_dashboard as bd
from fakes import build_sample


@pytest.fixture(scope="module")
def sample_dir(tmp_path_factory):
    import yaml
    from conftest import ROOT
    cfg = yaml.safe_load((ROOT / "config.yaml").read_text())
    d = tmp_path_factory.mktemp("sample")
    build_sample(d, cfg, days=21)
    return d, cfg


def test_renders_with_empty_data(tmp_path, cfg):
    out = bd.build(tmp_path / "data", tmp_path / "site", cfg, dt.date(2026, 12, 13))
    page = out.read_text()
    assert page.startswith("<!DOCTYPE html>")
    assert page.count(bd.EMPTY) >= 7
    assert "cdn.jsdelivr.net" in page and "Raleway" in page
    assert '"chart-data">{}' in page
    assert (tmp_path / "site" / ".nojekyll").exists()
    assert "Updated 2026-12-13 " in page
    assert re.search(r"Updated \d{4}-\d\d-\d\d, \d\d:\d\d \(Budapest time\)", bd.render(tmp_path / "data", cfg))


def test_renders_with_sample_data(tmp_path, sample_dir):
    data, cfg = sample_dir
    page = bd.build(data, tmp_path / "site", cfg, dt.date(2026, 12, 13)).read_text()
    for cid in ("ts-pypi", "ts-gh", "ts-book", "ts-site", "ref-chart", "funnel-chart"):
        assert f'id="{cid}"' in page, cid
    assert "fuzzyclust" in page and "adatbanyaszat" in page
    assert 'class="sortable"' in page
    assert "Up " in page or "Down " in page
    # internal status must not be shown
    assert "last_run" not in page and "Checks" not in page and "skipped" not in page
    assert "scikit-learn" not in page
    # all chart ids referenced in the JSON exist as divs
    ids = re.findall(r'<div class="chart" id="([^"]+)"', page)
    assert len(ids) == len(set(ids)) >= 6
    sections = set(re.findall(r'<section id="([^"]+)"', page))
    assert not sections & set(ids), "chart ids must not collide with section ids"


def test_kpis_from_sample(sample_dir, cfg):
    data, cfg = sample_dir
    m = bd.Model(data, cfg)
    kp = {k["label"]: k for k in m.kpis()}
    assert not kp["pip installs"]["empty"] and kp["pip installs"]["prev"] is not None
    assert kp["PDF and EPUB downloads"]["cur"] is not None and kp["PDF and EPUB downloads"]["cur"] >= 0
    assert kp["Book readers"]["total"] > 0
    prods = {p["item"]: p for p in m.products()}
    assert prods["fuzzyclust"]["pip"] > 0 and prods["fuzzyclust"]["stars"] is not None
    assert prods["adatbanyaszat"]["assets"] > 0 and prods["adatbanyaszat"]["type"] == "book"


def test_window_helpers():
    idx = pd.date_range("2026-11-01", periods=21, freq="D")
    s = pd.Series(1.0, index=idx)
    assert bd.window_daily(s) == (7.0, 7.0)
    assert bd.window_daily(s[-10:]) == (7.0, None)
    c = pd.Series(range(21), index=idx, dtype=float)
    assert bd.window_cumulative(c) == (7.0, 7.0)
    assert bd.window_cumulative(c[-8:]) == (7.0, None)


def test_cumulative_new_asset_starts_at_zero():
    df = pd.DataFrame({"date": pd.to_datetime(["2026-12-01", "2026-12-02", "2026-12-02"]),
                       "item": ["a", "a", "a"], "dim": ["x", "x", "y"], "metric": ["m"] * 3, "value": [10, 12, 5]})
    s = bd.cumulative_series(df)
    assert list(s.values) == [10, 17]


def test_domain_normalisation():
    assert bd.domain_of("Google") == "google.com"
    assert bd.domain_of("www.google.hu") == "google.com"
    assert bd.domain_of("https://www.linkedin.com/feed") == "linkedin.com"
    assert bd.domain_of("(direct)") == "direct / unknown"
    assert bd.link_category("https://github.com/x/y", "event_click") == "GitHub"
    assert bd.link_category("https://example.org/a.pdf", "event_click") == "PDF and files"


def test_external_website_is_separate_from_books(tmp_path, sample_dir):
    data, cfg = sample_dir
    m = bd.Model(data, cfg)
    site = "macroscope.abonyilab.com"
    kp = {k["label"]: k for k in m.kpis()}
    all_visits = bd.sel(m.df, "goatcounter", "visits")["value"].sum()
    assert kp[f"{site} visits"]["total"] > 0
    assert kp["Book readers"]["total"] + kp[f"{site} visits"]["total"] == all_visits
    assert site not in {p["item"] for p in m.products()}
    page = bd.build(data, tmp_path / "site", cfg, dt.date(2026, 12, 13)).read_text()
    assert 'id="ts-website0"' in page and "https://macroscope.abonyilab.com/en/orszag/HU" in page


def test_total_only_website_has_no_page_figures(tmp_path, sample_dir):
    data, cfg = sample_dir
    site = "balatonecho.abonyilab.com"
    conf = next(s for s in cfg["goatcounter"]["sites"] if s["label"] == site)
    assert conf["total_only"] is True
    with (data / "goatcounter.csv").open("a", encoding="utf-8") as f:
        for day, n in (("2026-12-11", 0), ("2026-12-12", 7), ("2026-12-13", 5)):
            f.write(f"{day},goatcounter,{site},/balatonecho,visits,{n}\n")
    m = bd.Model(data, cfg)
    html = bd.render_website(m, conf, {}, 1)
    assert 'id="ts-website1"' in html and "12 in the last" in html and "Counting began on 2026-12-12" in html
    assert "Top pages" not in html and "/balatonecho" not in html
    assert site not in {p["item"] for p in m.products()}


def test_running_day_is_not_joined_to_the_line():
    days = pd.date_range("2026-12-30", "2027-01-02")
    series = {"Visits": pd.Series([16, 8, 4, 0], index=days)}
    spec, running = bd.visits_chart(series, pd.Timestamp("2027-01-02"))
    line, point = spec["data"]
    assert running and line["x"][-1] == "2027-01-01" and line["y"] == [16, 8, 4]
    assert point["x"] == ["2027-01-02"] and point["y"] == [0] and point["marker"]["symbol"] == "circle-open"
    spec, running = bd.visits_chart(series, pd.Timestamp("2027-01-03"))      # every day is over
    assert not running and len(spec["data"]) == 1 and spec["data"][0]["y"] == [16, 8, 4, 0]
    assert bd.visits_chart({}, pd.Timestamp("2027-01-03")) == (None, False)
