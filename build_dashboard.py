#!/usr/bin/env python3
"""Render the static dashboard (docs/index.html) from the tidy CSV files in data/.

The page is a single self-contained HTML file; only Plotly and the web
fonts are loaded from CDNs. It renders with empty data (first run): every
section without data shows a short neutral note instead.
"""
from __future__ import annotations

import argparse
import datetime as dt
import html
import json
import re
from pathlib import Path
from urllib.parse import urlparse
from zoneinfo import ZoneInfo

import pandas as pd
import yaml

ROOT = Path(__file__).resolve().parent
PLOTLY = "https://cdn.jsdelivr.net/npm/plotly.js-dist-min@2.35.2/plotly.min.js"
FONTS = ("https://fonts.googleapis.com/css2?family=IBM+Plex+Sans:wght@400;500;600"
         "&family=IBM+Plex+Serif:wght@400;500&family=Raleway:wght@500;600;700&display=swap")
PRIMARY = "#285780"
# Categorical order validated for colour-vision deficiency (blue first, brand-adjacent).
PALETTE = ["#2370cd", "#f47230", "#00b894", "#f2a600", "#ee7fac", "#008a17", "#6a4ce2"]
OTHER = "#9c9c9c"
EMPTY = "Data collection starts once this source is connected."
SOURCES = ["github_public", "github_traffic", "pypi", "conda", "zenodo", "goatcounter", "ga4", "search_console",
           "tracking", "youtube"]
SOURCE_LABELS = {
    "github_public": "GitHub API (stars, release asset downloads)",
    "github_traffic": "GitHub traffic API (views, clones, referrers)",
    "pypi": "PyPI via pypistats.org (downloads without mirrors)",
    "conda": "Anaconda.org (conda-forge downloads)",
    "zenodo": "Zenodo (record views and downloads)",
    "goatcounter": "GoatCounter (visits to the online books, macroscope.abonyilab.com and balatonecho.abonyilab.com)",
    "ga4": "Google Analytics 4 (abonyilab.com)",
    "search_console": "Google Search Console (abonyilab.com and the GitHub Pages portal)",
    "tracking": "Daily check of the GitHub Pages sites for the GoatCounter and GA4 snippets",
    "youtube": "YouTube Data API (public video views, likes, comments and subscribers)",
}
TYPE_LABELS = {"package": "Package", "book": "Book", "portal": "Portal", "record": "Zenodo record", "other": "Repository"}


# ----------------------------------------------------------------------------- data access
def load_data(data_dir: Path) -> pd.DataFrame:
    frames = []
    for src in SOURCES:
        p = data_dir / f"{src}.csv"
        if p.exists() and p.stat().st_size > 0:
            try:
                frames.append(pd.read_csv(p, dtype={"item": str, "dim": str, "metric": str, "source": str},
                                          keep_default_na=False))
            except (pd.errors.EmptyDataError, ValueError):
                continue
    if not frames:
        return pd.DataFrame(columns=["date", "source", "item", "dim", "metric", "value"])
    df = pd.concat(frames, ignore_index=True)
    df["date"] = pd.to_datetime(df["date"], errors="coerce")
    df["value"] = pd.to_numeric(df["value"], errors="coerce")
    return df.dropna(subset=["date", "value"])


def load_json(path: Path, default):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return default


def sel(df, source, metrics=None, item=None, dim=None):
    m = df["source"] == source
    if metrics is not None:
        metrics = [metrics] if isinstance(metrics, str) else list(metrics)
        m &= df["metric"].isin(metrics)
    if item is not None:
        m &= df["item"] == item
    if dim is not None:
        m &= df["dim"] == dim
    return df[m]


def zenodo_rows(df, kind: str):
    """Zenodo rows for 'views' or 'downloads', preferring the all-versions counter."""
    z = sel(df, "zenodo", [kind, f"version_{kind}"])
    if z.empty:
        return z
    with_version = set(z.loc[z["metric"] == f"version_{kind}", "dim"])
    keep = (z["metric"] == f"version_{kind}") | (~z["dim"].isin(with_version))
    return z[keep]


def daily_series(rows) -> pd.Series:
    if rows.empty:
        return pd.Series(dtype=float)
    return rows.groupby("date")["value"].sum().sort_index()


def cumulative_series(rows) -> pd.Series:
    """Total of cumulative counters per snapshot date (carry forward, new keys start at 0)."""
    if rows.empty:
        return pd.Series(dtype=float)
    piv = rows.pivot_table(index="date", columns=["item", "dim", "metric"], values="value", aggfunc="last")
    piv = piv.sort_index().ffill().fillna(0)
    return piv.sum(axis=1)


def value_at(s: pd.Series, when) -> float | None:
    s = s[s.index <= when]
    return None if s.empty else float(s.iloc[-1])


def window_daily(s: pd.Series, days: int = 7, end=None):
    """(current window, previous window) sums; None where data do not cover the window."""
    if s.empty:
        return None, None
    end = end or s.index.max()
    cur = float(s[(s.index > end - pd.Timedelta(days=days)) & (s.index <= end)].sum())
    prev = None
    if s.index.min() <= end - pd.Timedelta(days=2 * days - 1):
        prev = float(s[(s.index > end - pd.Timedelta(days=2 * days)) & (s.index <= end - pd.Timedelta(days=days))].sum())
    return cur, prev


def window_cumulative(s: pd.Series, days: int = 7, end=None):
    if s.empty:
        return None, None
    end = end or s.index.max()
    t_end = value_at(s, end)
    t1 = value_at(s, end - pd.Timedelta(days=days))
    t2 = value_at(s, end - pd.Timedelta(days=2 * days))
    cur = None if t1 is None or t_end is None else max(t_end - t1, 0.0)
    prev = None if t2 is None or t1 is None else max(t1 - t2, 0.0)
    return cur, prev


def domain_of(name: str) -> str:
    n = (name or "").strip().lower()
    if not n or n in {"(direct)", "(none)", "(not set)", "direct"}:
        return "direct / unknown"
    if "://" in n:
        n = urlparse(n).netloc or n
    n = n.split("/")[0].removeprefix("www.").removeprefix("m.")
    aliases = {"google": "google.com", "bing": "bing.com", "duckduckgo": "duckduckgo.com", "github": "github.com",
               "linkedin": "linkedin.com", "lnkd.in": "linkedin.com", "t.co": "x.com", "twitter.com": "x.com",
               "facebook": "facebook.com", "l.facebook.com": "facebook.com", "baidu": "baidu.com",
               "yandex": "yandex.com", "chatgpt.com": "chatgpt.com", "pypi": "pypi.org"}
    if n in aliases:
        return aliases[n]
    if re.match(r"^google\.[a-z.]+$", n):
        return "google.com"
    return n


def link_category(url: str, event: str) -> str:
    u = (url or "").lower()
    host = urlparse(u).netloc
    if "github.com" in host or host.endswith("github.io"):
        return "GitHub"
    if "zenodo.org" in host or "doi.org/10.5281" in u:
        return "Zenodo"
    if u.split("?")[0].endswith((".pdf", ".epub")) or event == "event_file_download":
        return "PDF and files"
    return "Other sites"


# ----------------------------------------------------------------------------- formatting
def fmt_int(v) -> str:
    if v is None or (isinstance(v, float) and pd.isna(v)):
        return "&ndash;"
    return f"{int(round(v)):,}".replace(",", "&#8239;")


def fmt_pos(v) -> str:
    return "" if v is None or pd.isna(v) else f"{float(v):.1f}"


def esc(s) -> str:
    return html.escape(str(s or ""), quote=True)


def change_text(cur, prev) -> str:
    if cur is None or prev is None:
        return "No comparison yet"
    if prev == 0:
        return "New this week" if cur > 0 else "No change vs previous 7 days"
    pct = (cur - prev) / prev * 100
    if abs(pct) < 0.5:
        return "No change vs previous 7 days"
    return f"{'Up' if pct > 0 else 'Down'} {abs(pct):.0f}% vs previous 7 days"


def empty_note() -> str:
    return f'<p class="empty">{EMPTY}</p>'


# ----------------------------------------------------------------------------- model
class Model:
    def __init__(self, data_dir: Path, cfg: dict):
        self.cfg = cfg or {}
        self.df = load_data(data_dir)
        self.catalog = load_json(data_dir / "catalog.json", {})
        self.zen_meta = load_json(data_dir / "zenodo_records.json", {})
        self.videos = load_json(data_dir / "youtube_videos.json", {})
        self.window = int((self.cfg.get("dashboard") or {}).get("window_days", 28))
        self.site = (self.cfg.get("ga4") or {}).get("site_label", "abonyilab.com")
        self.websites = (self.cfg.get("goatcounter") or {}).get("sites") or []
        self.end = self.df["date"].max() if not self.df.empty else None
        self.sources_with_data = sorted(set(self.df["source"])) if not self.df.empty else []

    def label(self, item: str) -> str:
        p = self.catalog.get(item) or {}
        return p.get("label") or item

    def ptype(self, item: str) -> str:
        return (self.catalog.get(item) or {}).get("type", "other")

    # series used in several places
    def book_rows(self):
        """GoatCounter visits without the separately reported websites."""
        v = sel(self.df, "goatcounter", "visits")
        return v[~v["item"].isin([s["label"] for s in self.websites])]

    def s_book(self):
        return daily_series(self.book_rows())

    def s_website(self, label: str):
        return daily_series(sel(self.df, "goatcounter", "visits", item=label))

    def s_assets(self, item=None):
        return cumulative_series(sel(self.df, "github_public", ["downloads_book_pdf", "downloads_book_epub"], item=item))

    def s_pypi(self):
        return daily_series(sel(self.df, "pypi", "downloads"))

    def s_conda(self):
        return cumulative_series(sel(self.df, "conda", "downloads"))

    def s_zenodo(self):
        return cumulative_series(zenodo_rows(self.df, "downloads"))

    def s_ghviews(self):
        return daily_series(sel(self.df, "github_traffic", "views"))

    def s_site(self):
        return daily_series(sel(self.df, "ga4", "active_users", dim=""))

    def s_videos(self, product=None):
        v = sel(self.df, "youtube", "views")
        if product is not None:
            v = v[v["dim"].isin([k for k, i in self.videos.items() if i.get("product") == product])]
        return cumulative_series(v)

    @property
    def has_videos(self) -> bool:
        return "youtube" in self.sources_with_data

    def tracking(self) -> dict[str, dict]:
        """repo -> {"goatcounter": 0/1, "ga4": 0/1, "reachable": 0/1} from the latest check of its start page."""
        t = sel(self.df, "tracking")
        if t.empty:
            return {}
        t = t[t["date"] == t["date"].max()]
        out: dict[str, dict] = {}
        for (item, metric), g in t.groupby(["item", "metric"]):
            out.setdefault(item, {})[metric] = int(g["value"].min())  # every checked page must carry it
        return out

    def kpis(self) -> list[dict]:
        specs = [
            ("Book readers", "Visits to the online books", self.s_book(), "daily"),
            ("PDF and EPUB downloads", "Release assets on GitHub", self.s_assets(), "cumulative"),
            ("pip installs", "PyPI downloads, mirrors excluded", self.s_pypi(), "daily"),
            ("conda installs", "conda-forge downloads", self.s_conda(), "cumulative"),
            ("Zenodo downloads", "All versions of the archived records", self.s_zenodo(), "cumulative"),
            ("GitHub repository views", "Page views of the repositories", self.s_ghviews(), "daily"),
            (f"{self.site} visitors", "Daily active users, summed", self.s_site(), "daily"),
        ]
        for s in self.websites:
            specs.append((f"{s['label']} visits", "Visits to all pages, repeat views counted once",
                          self.s_website(s["label"]), "daily"))
        if self.has_videos:
            specs.append(("Video views", "Public videos on the YouTube channel", self.s_videos(), "cumulative"))
        out = []
        for label, sub, s, kind in specs:
            if s.empty:
                out.append({"label": label, "sub": sub, "empty": True})
                continue
            if kind == "daily":
                cur, prev = window_daily(s)
                total = float(s.sum())
                total_note = "since tracking began"
            else:
                cur, prev = window_cumulative(s)
                total = float(s.iloc[-1])
                total_note = "all time"
            out.append({"label": label, "sub": sub, "empty": False, "cur": cur, "prev": prev,
                        "total": total, "total_note": total_note})
        return out

    def products(self) -> list[dict]:
        df = self.df
        items = {k for k, v in self.catalog.items()}
        for src in ("github_public", "github_traffic", "pypi", "conda", "zenodo", "goatcounter"):
            items |= set(sel(df, src)["item"])
        items.discard("all")
        items.discard("")
        items -= {s["label"] for s in self.websites}   # shown in their own section
        rows = []
        track = self.tracking()
        for it in sorted(items, key=str.lower):
            def last_cum(rows_):
                s = cumulative_series(rows_)
                return None if s.empty else float(s.iloc[-1])

            def total(rows_):
                return None if rows_.empty else float(rows_["value"].sum())

            rec = {
                "item": it,
                "label": self.label(it),
                "type": self.ptype(it),
                "url": (self.catalog.get(it) or {}).get("pages_url") or (self.catalog.get(it) or {}).get("html_url", ""),
                "book": total(sel(df, "goatcounter", "visits", item=it)),
                "assets": last_cum(sel(df, "github_public", ["downloads_book_pdf", "downloads_book_epub"], item=it)),
                "pip": total(sel(df, "pypi", "downloads", item=it)),
                "conda": last_cum(sel(df, "conda", "downloads", item=it)),
                "zviews": last_cum(zenodo_rows(df[df["item"] == it], "views")),
                "zdown": last_cum(zenodo_rows(df[df["item"] == it], "downloads")),
                "ghviews": total(sel(df, "github_traffic", "views", item=it)),
                "video": None,
                "stars": None,
                "tracked": None,
            }
            vs = self.s_videos(product=it)
            if not vs.empty:
                rec["video"] = float(vs.iloc[-1])
            tr = track.get(it)
            if tr:
                if not tr.get("reachable", 1):
                    rec["tracked"] = "site down"
                elif tr.get("redirect") and "goatcounter" not in tr:
                    rec["tracked"] = "moved"
                else:
                    rec["tracked"] = "yes" if tr.get("goatcounter") else "no snippet"
            if not rec["url"]:
                for key in (self.catalog.get(it) or {}).get("zenodo") or []:
                    rec["url"] = (self.zen_meta.get(key) or {}).get("url", "")
                    break
            st = sel(df, "github_public", "stars", item=it)
            if not st.empty:
                rec["stars"] = float(st.sort_values("date")["value"].iloc[-1])
            rows.append(rec)
        return rows


# ----------------------------------------------------------------------------- charts
def base_layout(ytitle: str, height: int = 340) -> dict:
    return {
        "height": height,
        "margin": {"l": 56, "r": 16, "t": 12, "b": 40},
        "font": {"family": "IBM Plex Sans, sans-serif", "size": 12, "color": "#2b2b2b"},
        "paper_bgcolor": "#ffffff", "plot_bgcolor": "#ffffff",
        "hovermode": "x unified",
        "xaxis": {"showgrid": False, "linecolor": "#c9c9c9", "ticks": "outside", "tickcolor": "#c9c9c9"},
        "yaxis": {"title": {"text": ytitle}, "gridcolor": "#ececec", "zeroline": False, "rangemode": "tozero"},
        "legend": {"orientation": "h", "y": -0.18, "x": 0},
    }


def multi_line(per_item: dict[str, pd.Series], ytitle: str, labeler, top: int = 7) -> dict | None:
    per_item = {k: v for k, v in per_item.items() if not v.empty and v.sum() > 0}
    if not per_item:
        return None
    ranked = sorted(per_item, key=lambda k: -per_item[k].sum())
    shown, rest = ranked[:top], ranked[top:]
    traces = []
    for i, k in enumerate(sorted(shown, key=str.lower)):
        s = per_item[k]
        traces.append({"type": "scatter", "mode": "lines", "name": labeler(k),
                       "x": [d.strftime("%Y-%m-%d") for d in s.index], "y": [round(float(v), 2) for v in s.values],
                       "line": {"width": 2, "color": PALETTE[i % len(PALETTE)]},
                       "hovertemplate": "%{y:,.1f}<extra>" + html.escape(labeler(k)) + "</extra>"})
    if rest:
        s = pd.concat([per_item[k] for k in rest], axis=1).fillna(0).sum(axis=1).sort_index()
        traces.append({"type": "scatter", "mode": "lines", "name": f"Other ({len(rest)})",
                       "x": [d.strftime("%Y-%m-%d") for d in s.index], "y": [round(float(v), 2) for v in s.values],
                       "line": {"width": 2, "color": OTHER, "dash": "dot"},
                       "hovertemplate": "%{y:,.1f}<extra>Other</extra>"})
    layout = base_layout(ytitle)
    if len(traces) == 1:
        layout["showlegend"] = False
    return {"data": traces, "layout": layout}


def per_item_daily(rows, rolling: int | None = None, fill_days: bool = True) -> dict[str, pd.Series]:
    out = {}
    for it, g in rows.groupby("item"):
        s = g.groupby("date")["value"].sum().sort_index()
        if fill_days and len(s) > 1:
            s = s.reindex(pd.date_range(s.index.min(), s.index.max(), freq="D"), fill_value=0)
        if rolling:
            s = s.rolling(rolling, min_periods=1).mean()
        out[it] = s
    return out


def single_series_chart(series: dict[str, pd.Series], ytitle: str) -> dict | None:
    series = {k: v for k, v in series.items() if not v.empty}
    if not series:
        return None
    traces = []
    for i, (name, s) in enumerate(series.items()):
        traces.append({"type": "scatter", "mode": "lines", "name": name,
                       "x": [d.strftime("%Y-%m-%d") for d in s.index], "y": [float(v) for v in s.values],
                       "line": {"width": 2, "color": PALETTE[i]},
                       "hovertemplate": "%{y:,.0f}<extra>" + html.escape(name) + "</extra>"})
    layout = base_layout(ytitle)
    if len(traces) == 1:
        layout["showlegend"] = False
    return {"data": traces, "layout": layout}


def local_today() -> pd.Timestamp:
    """The running day in Budapest, the time zone of the GoatCounter account."""
    return pd.Timestamp(dt.datetime.now(ZoneInfo("Europe/Budapest")).date())


def visits_chart(series: dict[str, pd.Series], today: pd.Timestamp) -> tuple[dict | None, bool]:
    """Daily visits; the running day is an open circle that is not joined to the line.

    Joined to the line, a day that has just begun looked as if the visits had
    collapsed or the counter had stopped.
    """
    spec = single_series_chart(series, "Visits per day")
    if not spec:
        return None, False
    key = today.strftime("%Y-%m-%d")
    open_points = []
    for trace in spec["data"]:
        trace["mode"] = "lines+markers"     # a first single day would be invisible as a line
        if key in trace["x"]:
            i = trace["x"].index(key)
            y = trace["y"][i]
            trace["x"], trace["y"] = trace["x"][:i], trace["y"][:i]
            open_points.append({"type": "scatter", "mode": "markers", "name": trace["name"], "x": [key], "y": [y],
                                "showlegend": False, "cliponaxis": False,
                                "marker": {"symbol": "circle-open", "size": 9,
                                           "line": {"width": 2}, "color": trace["line"]["color"]},
                                "hovertemplate": "%{y:,.0f} so far today<extra>" + html.escape(trace["name"]) + "</extra>"})
    spec["data"] += open_points
    return spec, bool(open_points)


def hbar(labels: list[str], values: list[float], height: int | None = None, xtitle: str = "") -> dict:
    lab = list(reversed(labels))
    val = list(reversed(values))
    layout = base_layout("", height or max(180, 46 * len(labels) + 60))
    layout.update({"hovermode": "closest", "showlegend": False, "bargap": 0.35,
                   "margin": {"l": 230, "r": 60, "t": 8, "b": 36}})
    layout["xaxis"] = {"gridcolor": "#ececec", "title": {"text": xtitle}, "rangemode": "tozero"}
    layout["yaxis"] = {"automargin": True}
    return {"data": [{"type": "bar", "orientation": "h", "y": lab, "x": val, "marker": {"color": PALETTE[0]},
                      "text": [f"{int(v):,}" for v in val], "textposition": "outside", "cliponaxis": False,
                      "hovertemplate": "%{y}: %{x:,}<extra></extra>"}], "layout": layout}


def stacked_hbar(domains: list[str], series: dict[str, list[float]]) -> dict:
    layout = base_layout("", max(220, 34 * len(domains) + 90))
    layout.update({"barmode": "stack", "hovermode": "closest", "bargap": 0.3,
                   "margin": {"l": 170, "r": 16, "t": 8, "b": 40}})
    layout["xaxis"] = {"gridcolor": "#ececec", "title": {"text": "Visits or sessions"}, "rangemode": "tozero"}
    layout["yaxis"] = {"automargin": True}
    layout["legend"] = {"orientation": "h", "y": -0.12 if len(domains) > 6 else -0.25, "x": 0, "traceorder": "normal"}
    data = []
    for i, (name, vals) in enumerate(series.items()):
        data.append({"type": "bar", "orientation": "h", "name": name, "y": list(reversed(domains)),
                     "x": list(reversed(vals)), "marker": {"color": PALETTE[i], "line": {"color": "#fff", "width": 2}},
                     "hovertemplate": "%{y}: %{x:,}<extra>" + html.escape(name) + "</extra>"})
    return {"data": data, "layout": layout}


# ----------------------------------------------------------------------------- sections
def section(sid: str, title: str, intro: str, body: str) -> str:
    intro_html = f'<p class="intro">{intro}</p>' if intro else ""
    return f'<section id="{sid}"><h2>{esc(title)}</h2>{intro_html}{body}</section>'


def chart_div(cid: str, spec: dict | None, charts: dict, caption: str = "") -> str:
    if not spec:
        return empty_note()
    charts[cid] = spec
    cap = f'<p class="caption">{caption}</p>' if caption else ""
    return f'<div class="chart" id="{cid}"></div>{cap}'


def render_kpis(m: Model) -> str:
    cards = []
    for k in m.kpis():
        if k["empty"]:
            cards.append(f'<div class="kpi kpi-empty"><div class="kpi-label">{esc(k["label"])}</div>'
                         f'<div class="kpi-value">&ndash;</div><div class="kpi-sub">{esc(k["sub"])}</div>'
                         f'<div class="kpi-note">{EMPTY}</div></div>')
            continue
        cur = fmt_int(k["cur"]) if k["cur"] is not None else "&ndash;"
        cards.append(
            f'<div class="kpi"><div class="kpi-label">{esc(k["label"])}</div>'
            f'<div class="kpi-value">{cur}<span class="kpi-unit">last 7 days</span></div>'
            f'<div class="kpi-change">{esc(change_text(k["cur"], k["prev"]))}</div>'
            f'<div class="kpi-total">{fmt_int(k["total"])} {esc(k["total_note"])}</div>'
            f'<div class="kpi-sub">{esc(k["sub"])}</div></div>')
    return f'<div class="kpis">{"".join(cards)}</div>'


def render_products(m: Model) -> str:
    rows = m.products()
    if not rows:
        return empty_note()
    cols = [("label", "Product", "text"), ("type", "Type", "text"), ("book", "Book reads", "num"),
            ("assets", "PDF and EPUB", "num"), ("pip", "pip installs", "num"), ("conda", "conda installs", "num"),
            ("zviews", "Zenodo views", "num"), ("zdown", "Zenodo downloads", "num"),
            ("ghviews", "GitHub views", "num"), ("stars", "Stars", "num"), ("tracked", "Page visits measured", "text")]
    if m.has_videos:
        cols.insert(-2, ("video", "Video views", "num"))
    head = "".join(f'<th data-kind="{k}" class="{"num" if k == "num" else ""}" tabindex="0" role="button">'
                   f'{esc(t)}</th>' for _, t, k in cols)
    body = []
    order = {"book": 0, "package": 1, "portal": 2, "record": 3, "other": 4}
    for r in sorted(rows, key=lambda r: (order.get(r["type"], 9), r["label"].lower())):
        cells = []
        for key, _, kind in cols:
            v = r[key]
            if key == "label":
                name = esc(v)
                if r["url"]:
                    name = f'<a href="{esc(r["url"])}">{name}</a>'
                cells.append(f'<td data-v="{esc(str(v).lower())}">{name}</td>')
            elif key == "type":
                t = TYPE_LABELS.get(v, "Repository")
                cells.append(f'<td data-v="{esc(t)}">{esc(t)}</td>')
            elif key == "tracked":
                t = v or ""
                cls = ' class="warn"' if t and t != "yes" else ""
                cells.append(f'<td data-v="{esc(t)}"{cls}>{esc(t)}</td>')
            else:
                sv = "" if v is None else f"{v:.0f}"
                cells.append(f'<td class="num" data-v="{sv}">{fmt_int(v) if v is not None else ""}</td>')
        body.append("<tr>" + "".join(cells) + "</tr>")
    note = ('<p class="caption">Click a column header to sort. Book reads, pip installs and GitHub views are summed '
            'since tracking began; PDF, EPUB, conda and Zenodo figures are lifetime counters reported by each '
            'service. An empty cell means the product is not published on that channel or the source is not '
            'connected yet.</p>')
    missing = sorted(r["label"] for r in rows if r.get("tracked") in ("no snippet", "site down"))
    if missing:
        note += ('<p class="caption warn">Page visits are not measured yet on: ' + esc(", ".join(missing)) +
                 '. Add the GoatCounter snippet (tools/add_goatcounter.py) to start counting.</p>')
    return (f'<div class="table-wrap"><table class="sortable" id="products"><thead><tr>{head}</tr></thead>'
            f'<tbody>{"".join(body)}</tbody></table></div>{note}')


def render_timeseries(m: Model, charts: dict) -> str:
    df = m.df
    parts = []
    pypi = per_item_daily(sel(df, "pypi", "downloads"), rolling=7)
    parts.append('<div class="card"><h3>pip installs per package</h3>'
                 + chart_div("ts-pypi", multi_line(pypi, "Downloads per day", m.label), charts,
                             "Daily PyPI downloads, averaged over the preceding seven days to smooth out weekday effects. "
                             "Packages beyond the seven most downloaded are combined into one dotted line.")
                 + "</div>")
    gh = per_item_daily(sel(df, "github_traffic", "views"))
    parts.append('<div class="card"><h3>GitHub repository views</h3>'
                 + chart_div("ts-gh", multi_line(gh, "Views per day", m.label), charts,
                             "Daily page views of each repository on github.com, as reported by the GitHub traffic API.")
                 + "</div>")
    book = per_item_daily(m.book_rows())
    parts.append('<div class="card"><h3>Book reads per book</h3>'
                 + chart_div("ts-book", multi_line(book, "Visits per day", m.label), charts,
                             "Daily visits to the pages of each online book, attributed by the first part of the page address.")
                 + "</div>")
    site = {"Page views": daily_series(sel(df, "ga4", "pageviews", dim="")),
            "Visitors": daily_series(sel(df, "ga4", "active_users", dim=""))}
    parts.append(f'<div class="card"><h3>{esc(m.site)} page views</h3>'
                 + chart_div("ts-site", single_series_chart(site, "Per day"), charts,
                             f"Daily page views and active users of {esc(m.site)} from Google Analytics.")
                 + "</div>")
    return f'<div class="grid2">{"".join(parts)}</div>'


def render_referrers(m: Model, charts: dict) -> str:
    df = m.df
    agg: dict[str, dict[str, float]] = {}
    labels = {"gh": "GitHub repositories", "ga": m.site, "gc": "Online books"}
    site_keys = {s["label"]: f"site{i}" for i, s in enumerate(m.websites)}
    labels.update({k: name for name, k in site_keys.items()})

    gh = sel(df, "github_traffic", "referrer_14d_views")
    if not gh.empty:
        latest = gh[gh["date"] == gh["date"].max()]
        for name, v in latest.groupby("dim")["value"].sum().items():
            agg.setdefault(domain_of(name), {}).setdefault("gh", 0)
            agg[domain_of(name)]["gh"] += v
    if m.end is not None:
        start = m.end - pd.Timedelta(days=m.window)
        ga = sel(df, "ga4", "source_sessions")
        for name, v in ga[ga["date"] > start].groupby("dim")["value"].sum().items():
            agg.setdefault(domain_of(name), {}).setdefault("ga", 0)
            agg[domain_of(name)]["ga"] += v
        gc = sel(df, "goatcounter", "referrer_visits")
        gc = gc[gc["date"] > start]
        for (item, name), v in gc.groupby(["item", "dim"])["value"].sum().items():
            d = agg.setdefault(domain_of(name), {})
            if item in site_keys:       # part of "all", so take it out of the books
                d[site_keys[item]] = d.get(site_keys[item], 0) + v
                d["gc"] = d.get("gc", 0) - v
            else:
                d["gc"] = d.get("gc", 0) + v
        for d in agg.values():
            if "gc" in d:
                d["gc"] = max(d["gc"], 0)
    if not agg:
        return empty_note()
    present = [k for k in labels if any(k in v for v in agg.values())]
    top = sorted(agg, key=lambda d: -sum(agg[d].values()))[:12]
    spec = stacked_hbar(top, {labels[k]: [agg[d].get(k, 0) for d in top] for k in present})
    rows = "".join(
        f'<tr><td>{esc(d)}</td>' + "".join(f'<td class="num">{fmt_int(agg[d].get(k, 0))}</td>' for k in present)
        + f'<td class="num">{fmt_int(sum(agg[d].values()))}</td></tr>' for d in top)
    head = "".join(f'<th class="num">{esc(labels[k])}</th>' for k in present)
    table = (f'<div class="table-wrap"><table><thead><tr><th>Referring site</th>{head}<th class="num">Total</th>'
             f'</tr></thead><tbody>{rows}</tbody></table></div>')
    cap = (f"Referring sites grouped by domain. GitHub reports totals for the last 14 days; {esc(m.site)} sessions and "
           f"the visits counted by GoatCounter cover the last {m.window} days. Visits without a referrer appear as direct or unknown.")
    return chart_div("ref-chart", spec, charts, cap) + table


def render_site(m: Model) -> str:
    df = m.df
    if m.end is None:
        return empty_note()
    start = m.end - pd.Timedelta(days=m.window)
    blocks = []

    pages = sel(df, "ga4", ["page_views", "page_users"])
    pages = pages[pages["date"] > start]
    if pages.empty:
        blocks.append(f'<div class="card"><h3>Top pages</h3>{empty_note()}</div>')
    else:
        p = pages.pivot_table(index="dim", columns="metric", values="value", aggfunc="sum").fillna(0)
        p = p.sort_values("page_views" if "page_views" in p else p.columns[0], ascending=False).head(15)
        rows = "".join(f'<tr><td class="path">{esc(idx)}</td><td class="num">{fmt_int(r.get("page_views", 0))}</td>'
                       f'<td class="num">{fmt_int(r.get("page_users", 0))}</td></tr>' for idx, r in p.iterrows())
        blocks.append(f'<div class="card"><h3>Top pages</h3><div class="table-wrap"><table><thead><tr><th>Page</th>'
                      f'<th class="num">Views</th><th class="num">Users</th></tr></thead><tbody>{rows}</tbody></table>'
                      f'</div><p class="caption">Last {m.window} days. Users are summed per day.</p></div>')

    ev = sel(df, "ga4", ["event_click", "event_file_download"])
    ev = ev[ev["date"] > start]
    if ev.empty:
        blocks.append(f'<div class="card"><h3>Outbound clicks</h3>{empty_note()}</div>')
    else:
        ev = ev.assign(cat=[link_category(u, e) for u, e in zip(ev["dim"], ev["metric"])])
        cats = ev.groupby("cat")["value"].sum().sort_values(ascending=False)
        links = ev.groupby("dim")["value"].sum().sort_values(ascending=False).head(10)
        crow = "".join(f'<tr><td>{esc(c)}</td><td class="num">{fmt_int(v)}</td></tr>' for c, v in cats.items())
        lrow = "".join(f'<tr><td class="path"><a href="{esc(u)}">{esc(u)}</a></td><td class="num">{fmt_int(v)}</td></tr>'
                       for u, v in links.items())
        blocks.append(f'<div class="card"><h3>Outbound clicks</h3><div class="table-wrap"><table><thead><tr>'
                      f'<th>Destination</th><th class="num">Clicks</th></tr></thead><tbody>{crow}</tbody></table></div>'
                      f'<div class="table-wrap"><table><thead><tr><th>Most clicked links</th><th class="num">Clicks</th>'
                      f'</tr></thead><tbody>{lrow}</tbody></table></div><p class="caption">Clicks from {esc(m.site)} '
                      f'to other sites and file downloads in the last {m.window} days.</p></div>')

    q = sel(df, "search_console", ["query_clicks", "query_impressions", "query_position"])
    q = q[q["date"] > start]
    if q.empty:
        blocks.append(f'<div class="card"><h3>Top Google search queries</h3>{empty_note()}</div>')
    else:
        multi = q["item"].nunique() > 1
        if multi:
            q = q.assign(dim=[f"{d}\u2003[{i}]" for d, i in zip(q["dim"], q["item"])])
        p = q.pivot_table(index=["dim", "date"], columns="metric", values="value", aggfunc="sum").fillna(0)
        p["wpos"] = p.get("query_position", 0) * p.get("query_impressions", 0)
        g = p.groupby(level=0).sum()
        g["pos"] = g["wpos"] / g["query_impressions"].where(g["query_impressions"] > 0)
        g = g.sort_values(["query_clicks", "query_impressions"], ascending=False).head(15)
        rows = "".join(f'<tr><td>{esc(idx)}</td><td class="num">{fmt_int(r["query_clicks"])}</td>'
                       f'<td class="num">{fmt_int(r["query_impressions"])}</td>'
                       f'<td class="num">{fmt_pos(r["pos"])}</td></tr>'
                       for idx, r in g.iterrows())
        blocks.append(f'<div class="card"><h3>Top Google search queries</h3><div class="table-wrap"><table><thead><tr>'
                      f'<th>Query</th><th class="num">Clicks</th><th class="num">Impressions</th>'
                      f'<th class="num">Average position</th></tr></thead><tbody>{rows}</tbody></table></div>'
                      f'<p class="caption">Google search results that showed '
                      f'{"our sites (site in brackets)" if multi else esc(m.site)} in the last {m.window} days. '
                      f'Average position is weighted by impressions; 1 is the top result.</p></div>')
    return f'<div class="grid2">{blocks[0]}{blocks[1]}</div><div class="full">{blocks[2]}</div>'


def pip_per_day(m: Model, product: str, published: str, days: int = 14):
    """Mean daily pip installs in the ``days`` before and from publication; None below 7 observed days."""
    pip = sel(m.df, "pypi", "downloads")
    s = daily_series(pip[pip["item"] == product])
    if s.empty or not published:
        return None, None
    s = s.reindex(pd.date_range(s.index.min(), pip["date"].max(), freq="D"), fill_value=0)
    day = pd.Timestamp(published)
    before = s[(s.index < day) & (s.index >= day - pd.Timedelta(days=days))]
    after = s[(s.index >= day) & (s.index < day + pd.Timedelta(days=days))]
    return tuple(float(x.mean()) if len(x) >= 7 else None for x in (before, after))


def render_videos(m: Model, charts: dict) -> str:
    yt = sel(m.df, "youtube")
    snap = yt["date"].max()
    now = yt[yt["date"] == snap]
    public = {k: v for k, v in m.videos.items() if v.get("public")}
    subs = daily_series(sel(yt, "youtube", "subscribers"))
    total = m.s_videos()
    cards = [("Subscribers", float(subs.iloc[-1]) if not subs.empty else None), ("Public videos", len(public)),
             ("Views, all time", float(total.iloc[-1]) if not total.empty else None)]
    head = "".join(f'<div class="kpi"><div class="kpi-label">{esc(t)}</div><div class="kpi-value">{fmt_int(v)}</div></div>'
                   for t, v in cards)
    parts = [f'<div class="kpis">{head}</div>']

    wait = '<p class="empty">The chart appears after the second daily reading.</p>'
    new = total.diff().dropna().clip(lower=0)
    cards2 = [("New views per day", "ts-video", new, "Views per day", "Difference between consecutive daily readings, all videos."),
              ("Subscribers over time", "ts-subs", subs if len(subs) > 1 else subs[:0], "Subscribers",
               "YouTube rounds the public subscriber count down to three significant digits above 1,000.")]
    parts.append('<div class="grid2 full">' + "".join(
        f'<div class="card"><h3>{t}</h3>'
        + (chart_div(cid, single_series_chart({t: s}, y), charts, cap) if not s.empty else wait) + "</div>"
        for t, cid, s, y, cap in cards2) + "</div>")

    def metric(vid, name):
        r = now[(now["dim"] == vid) & (now["metric"] == name)]["value"]
        return None if r.empty else float(r.iloc[0])

    rows = []
    for vid, v in sorted(public.items(), key=lambda kv: -(metric(kv[0], "views") or 0)):
        s = cumulative_series(sel(yt, "youtube", "views", dim=vid))
        week = window_cumulative(s, end=snap)[0]
        if week is None and not s.empty and v["published"] and pd.Timestamp(v["published"]) > snap - pd.Timedelta(days=7):
            week = float(s.iloc[-1])  # published within the week: every view is recent
        nums = [metric(vid, "views"), week, metric(vid, "likes"), metric(vid, "comments")]
        rows.append(f'<tr><td data-v="{esc(v["title"].lower())}"><a href="https://www.youtube.com/watch?v={esc(vid)}">'
                    f'{esc(v["title"])}</a></td><td data-v="{esc(v["published"])}">{esc(v["published"])}</td>'
                    + "".join(f'<td class="num" data-v="{"" if n is None else int(n)}">{fmt_int(n)}</td>' for n in nums)
                    + "</tr>")
    cols = [("Video", 0), ("Published", 0), ("Views", 1), ("Last 7 days", 1), ("Likes", 1), ("Comments", 1)]
    th = "".join(f'<th data-kind="{"num" if n else "text"}" class="{"num" if n else ""}" tabindex="0" role="button">{t}</th>'
                 for t, n in cols)
    parts.append(f'<div class="card full"><h3>Videos</h3><div class="table-wrap"><table class="sortable"><thead><tr>{th}'
                 f'</tr></thead><tbody>{"".join(rows)}</tbody></table></div></div>')

    prows = []
    first: dict[str, str] = {}
    for v in public.values():
        if v.get("product") and (m.catalog.get(v["product"]) or {}).get("pypi"):
            first[v["product"]] = min(first.get(v["product"], v["published"]), v["published"])
    for p in sorted(first, key=str.lower):
        s = m.s_videos(product=p)
        before, after = pip_per_day(m, p, first[p])
        prows.append(f'<tr><td>{esc(m.label(p))}</td><td>{esc(first[p])}</td>'
                     f'<td class="num">{fmt_int(None if s.empty else s.iloc[-1])}</td>'
                     + "".join(f'<td class="num">{fmt_pos(x) or "&ndash;"}</td>' for x in (before, after)) + "</tr>")
    if prows:
        parts.append('<div class="card full"><h3>Package videos and pip installs</h3><div class="table-wrap"><table><thead><tr>'
                     '<th>Package</th><th>First video</th><th class="num">Video views</th>'
                     '<th class="num">pip installs per day, before</th><th class="num">pip installs per day, after</th>'
                     f'</tr></thead><tbody>{"".join(prows)}</tbody></table></div><p class="caption">Average daily pip installs in '
                     'the 14 days before the first video and in the first 14 days from its publication, shown once at least '
                     'seven days are available. New releases and automated downloads also move these figures, so a rise is '
                     'not proof that the video caused it.</p></div>')
    return "".join(parts)


RUNNING_DAY = "The open circle is today so far. "


def site_page_name(path: str, prefix: str) -> str:
    """Readable page address on the website itself: /macroscope/hu/orszag/HU -> /hu/orszag/HU"""
    p = "/" + prefix.strip("/")
    return (path[len(p):] if path == p or path.startswith(p + "/") else path) or "/"


def render_website(m: Model, s: dict, charts: dict, idx: int) -> str:
    v = sel(m.df, "goatcounter", "visits", item=s["label"])
    if m.end is None or not (v["value"] > 0).any():
        return empty_note()
    v = v[v["date"] >= v.loc[v["value"] > 0, "date"].min()]    # zeros before the counter was installed
    if s.get("total_only"):     # the website sends one shared path, so there is nothing to break down
        spec, running = visits_chart({"Visits": daily_series(v)}, local_today())
        n = v.loc[v["date"] > m.end - pd.Timedelta(days=m.window), "value"].sum()
        return ('<div class="card"><h3>Visits per day</h3>'
                + chart_div(f"ts-website{idx}", spec, charts,
                            f"Daily visits to {esc(s['label'])}, all pages together; {fmt_int(n)} in the last {m.window} days. "
                            "A visitor counts once in eight hours, however many pages are opened. "
                            + (RUNNING_DAY if running else "")
                            + f"Counting began on {v['date'].min().strftime('%Y-%m-%d')}.") + "</div>")
    v = v.assign(page=[site_page_name(p, s["prefix"]) for p in v["dim"]])
    lang = {"hu": "Hungarian", "en": "English"}
    v = v.assign(lang=[lang.get(p.strip("/").split("/")[0], "Other") for p in v["page"]])
    series = {k: daily_series(g) for k, g in v.groupby("lang")}
    spec, running = visits_chart(series, local_today())
    out = ['<div class="card"><h3>Visits per day</h3>'
           + chart_div(f"ts-website{idx}", spec, charts,
                       f"Daily visits to {esc(s['label'])} by page language. "
                       "A visitor counts once in eight hours on each page. "
                       + (RUNNING_DAY if running else "") + "Counting began on "
                       f"{v['date'].min().strftime('%Y-%m-%d')}.") + "</div>"]
    recent = v[v["date"] > m.end - pd.Timedelta(days=m.window)]
    top = recent.groupby("page")["value"].sum()
    top = top[top > 0].sort_values(ascending=False).head(15)
    base = s["url"].rstrip("/")
    rows = "".join(f'<tr><td class="path"><a href="{esc(base + p)}">{esc(p)}</a></td>'
                   f'<td class="num">{fmt_int(n)}</td></tr>' for p, n in top.items())
    table = (f'<div class="table-wrap"><table><thead><tr><th>Page</th><th class="num">Visits</th></tr></thead>'
             f'<tbody>{rows}</tbody></table></div>' if rows else empty_note())
    out.append(f'<div class="card"><h3>Top pages</h3>{table}<p class="caption">Last {m.window} days. Shared links '
               'open a country or topic page of their own.</p></div>')
    return f'<div class="grid2">{"".join(out)}</div>'


def render_funnel(m: Model, charts: dict) -> str:
    df = m.df
    if m.end is None:
        return empty_note()
    w = m.window
    start = m.end - pd.Timedelta(days=w)
    ev = sel(df, "ga4", ["event_click", "event_file_download"])
    ev = ev[ev["date"] > start]
    clicks = float(sum(v for u, e, v in zip(ev["dim"], ev["metric"], ev["value"])
                       if link_category(u, e) in ("GitHub", "Zenodo", "PDF and files")))
    gh = sel(df, "github_traffic", "views")
    gh_views = float(gh[gh["date"] > start]["value"].sum())
    bk = m.book_rows()
    book = float(bk[bk["date"] > start]["value"].sum())
    pip = sel(df, "pypi", "downloads")
    downloads = float(pip[pip["date"] > start]["value"].sum())
    for s in (m.s_assets(), m.s_conda(), m.s_zenodo()):
        cur, _ = window_cumulative(s, days=w, end=m.end)
        downloads += cur or 0
    steps = [(f"Outbound clicks on {m.site}", clicks), ("GitHub repository views", gh_views),
             ("Online book visits", book), ("Downloads and installs", downloads)]
    if not any(v > 0 for _, v in steps):
        return empty_note()
    spec = hbar([s for s, _ in steps], [v for _, v in steps], xtitle=f"Last {w} days")
    cap = (f"The path from the website to the products over the last {w} days. Clicks lead readers from {esc(m.site)} to "
           "GitHub, Zenodo and PDF files; repository and book visits measure attention; downloads and installs combine pip, "
           "conda, Zenodo and PDF or EPUB release downloads. Each stage is counted by a different service, so the bars "
           "show orders of magnitude rather than an exact conversion rate.")
    return chart_div("funnel-chart", spec, charts, cap)


CSS = """
:root{--primary:#285780;--ink:#1f2933;--muted:#5f6b76;--line:#e3e7eb;--soft:#f4f7fa}
*{box-sizing:border-box}
body{margin:0;background:#fff;color:var(--ink);font-family:'IBM Plex Sans',system-ui,sans-serif;font-size:15px;line-height:1.55}
header{border-top:6px solid var(--primary);border-bottom:1px solid var(--line);padding:28px 0 22px}
.wrap{max-width:1180px;margin:0 auto;padding:0 24px}
h1,h2,h3{font-family:'Raleway',sans-serif;color:var(--primary);margin:0}
h1{font-size:30px;font-weight:700;letter-spacing:.2px}
h2{font-size:22px;font-weight:700;margin-bottom:6px}
h3{font-size:16px;font-weight:600;margin-bottom:10px}
.subtitle{font-family:'IBM Plex Serif',serif;color:var(--muted);margin:6px 0 0;font-size:16px}
.updated{color:var(--muted);font-size:13px;margin-top:8px}
nav{margin-top:14px;display:flex;flex-wrap:wrap;gap:6px 18px;font-size:14px}
nav a{color:var(--primary);text-decoration:none;border-bottom:1px solid transparent}
nav a:hover{border-bottom-color:var(--primary)}
section{padding:30px 0 8px}
.intro{font-family:'IBM Plex Serif',serif;color:var(--muted);margin:0 0 16px;max-width:820px}
.kpis{display:grid;grid-template-columns:repeat(auto-fill,minmax(210px,1fr));gap:14px}
.kpi{border:1px solid var(--line);border-radius:6px;padding:14px 16px;background:#fff;border-top:3px solid var(--primary)}
.kpi-empty{border-top-color:var(--line);background:var(--soft)}
.kpi-label{font-family:'Raleway',sans-serif;font-weight:600;color:var(--primary);font-size:14px}
.kpi-value{font-size:30px;font-weight:600;margin:4px 0 0;font-variant-numeric:tabular-nums}
.kpi-unit{font-size:12px;font-weight:400;color:var(--muted);margin-left:6px}
.kpi-change{font-size:13px;color:var(--ink)}
.kpi-total{font-size:13px;color:var(--muted);margin-top:2px}
.kpi-sub{font-size:12px;color:var(--muted);margin-top:6px;border-top:1px solid var(--line);padding-top:6px}
.kpi-note{font-size:12px;color:var(--muted);margin-top:6px}
.grid2{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:18px}
.full{margin-top:18px}
.card{border:1px solid var(--line);border-radius:6px;padding:16px;min-width:0}
.chart{width:100%;min-height:200px}
.caption{font-size:13px;color:var(--muted);margin:8px 0 0}
.empty{color:var(--muted);font-style:italic;background:var(--soft);border-radius:4px;padding:12px 14px;margin:0}
.table-wrap{overflow-x:auto;margin-top:10px}
table{border-collapse:collapse;width:100%;font-size:14px}
th,td{padding:7px 9px;border-bottom:1px solid var(--line);text-align:left;vertical-align:top}
th{font-weight:600;color:var(--primary);background:var(--soft);vertical-align:bottom}
td.num,th.num{text-align:right;font-variant-numeric:tabular-nums}
td.warn,p.warn{color:#a4462b}
td.path{word-break:break-all;font-size:13px}
td a{color:var(--primary)}
table.sortable th{cursor:pointer;user-select:none}
table.sortable th[aria-sort=ascending]::after{content:" \\2191"}
table.sortable th[aria-sort=descending]::after{content:" \\2193"}
tbody tr:hover{background:#fafbfc}
footer{margin-top:36px;border-top:1px solid var(--line);padding:20px 0 40px;color:var(--muted);font-size:13px}
footer ul{margin:6px 0 0;padding-left:18px}
@media (max-width:900px){.grid2{grid-template-columns:1fr}}
"""

JS = """
(function(){
  var charts = JSON.parse(document.getElementById('chart-data').textContent);
  function draw(){
    if (!window.Plotly) return;
    Object.keys(charts).forEach(function(id){
      var el = document.getElementById(id); if (!el) return;
      Plotly.newPlot(el, charts[id].data, charts[id].layout, {displayModeBar:false, responsive:true});
    });
  }
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', draw); else draw();
  document.querySelectorAll('table.sortable').forEach(function(table){
    var ths = table.querySelectorAll('th');
    ths.forEach(function(th, idx){
      function sort(){
        var num = th.getAttribute('data-kind') === 'num';
        var dir = th.getAttribute('aria-sort') === 'descending' ? 'ascending' : 'descending';
        if (!num && !th.getAttribute('aria-sort')) dir = 'ascending';
        ths.forEach(function(o){ o.removeAttribute('aria-sort'); });
        th.setAttribute('aria-sort', dir);
        var body = table.tBodies[0];
        var rows = Array.prototype.slice.call(body.rows);
        rows.sort(function(a, b){
          var x = a.cells[idx].getAttribute('data-v'), y = b.cells[idx].getAttribute('data-v');
          var r;
          if (num) {
            var fx = x === '' ? -Infinity : parseFloat(x), fy = y === '' ? -Infinity : parseFloat(y);
            r = fx - fy;
          } else { r = x.localeCompare(y); }
          return dir === 'ascending' ? r : -r;
        });
        rows.forEach(function(r){ body.appendChild(r); });
      }
      th.addEventListener('click', sort);
      th.addEventListener('keydown', function(e){ if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); sort(); } });
    });
  });
})();
"""


def update_text(build_date: dt.date | None) -> str:
    """Time of the update in Budapest, so a visitor can tell how fresh the counts are."""
    if build_date is not None:
        return build_date.isoformat()
    return dt.datetime.now(ZoneInfo("Europe/Budapest")).strftime("%Y-%m-%d, %H:%M") + " (Budapest time)"


def render(data_dir: Path, cfg: dict, build_date: dt.date | None = None) -> str:
    m = Model(data_dir, cfg)
    dcfg = cfg.get("dashboard") or {}
    title = dcfg.get("title", "Readership and downloads")
    subtitle = dcfg.get("subtitle", "")
    updated = update_text(build_date)
    charts: dict = {}
    w = m.window
    body = [
        section("overview", "At a glance",
                "Readers and users of the books, Python packages and website over the last seven days, "
                "with lifetime totals where the source keeps them.", render_kpis(m)),
        section("products", "Products",
                "One row per book, package and portal, discovered automatically from the GitHub account.",
                render_products(m)),
        section("trends", "Trends over time", "", render_timeseries(m, charts)),
        section("referrers", "Where readers come from",
                "Sites that send visitors to the repositories, the website and the online books.",
                render_referrers(m, charts)),
        section("website", m.site,
                f"What visitors read on {esc(m.site)}, where they go next and what they searched for on Google.",
                render_site(m)),
        section("funnel", "From website to downloads",
                f"How attention moves from the website to the products and turns into downloads, last {w} days.",
                render_funnel(m, charts)),
    ]
    nav_items = [("overview", "At a glance"), ("products", "Products"), ("trends", "Trends"),
                 ("referrers", "Referrers"), ("website", m.site), ("funnel", "Website to downloads")]
    for i, s in enumerate(m.websites):
        about = f", {esc(s['about'])}" if s.get("about") else ""
        body.insert(-1, section(f"website{i}", s["label"],
                                f'Visits to <a href="{esc(s["url"])}">{esc(s["label"])}</a>{about}.',
                                render_website(m, s, charts, i)))
        nav_items.insert(-1, (f"website{i}", s["label"]))
    if m.has_videos:
        body.insert(3, section("videos", "Videos", "How the videos on the AbonyiLab YouTube channel are watched, and how "
                               "the package videos relate to installs.", render_videos(m, charts)))
        nav_items.insert(3, ("videos", "Videos"))
    latest_text = f"latest data {m.end.strftime('%Y-%m-%d')}" if m.end is not None else "no data collected yet"
    sources = "".join(f"<li>{esc(SOURCE_LABELS[s])}</li>" for s in SOURCES
                      if s != "youtube" or m.has_videos)
    nav = "".join(f'<a href="#{sid}">{esc(t)}</a>' for sid, t in nav_items)
    chart_json = json.dumps(charts, separators=(",", ":")).replace("</", "<\\/")
    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{esc(title)}</title>
<meta name="description" content="{esc(subtitle)}">
<link rel="preconnect" href="https://fonts.googleapis.com">
<link rel="preconnect" href="https://fonts.gstatic.com" crossorigin>
<link rel="stylesheet" href="{FONTS}">
<style>{CSS}</style>
</head>
<body>
<header><div class="wrap">
<h1>{esc(title)}</h1>
<p class="subtitle">{esc(subtitle)}</p>
<p class="updated">Updated {updated} &middot; {latest_text}</p>
<nav>{nav}</nav>
</div></header>
<main class="wrap">
{''.join(body)}
</main>
<footer><div class="wrap">
<p>Last update: {updated}. Visits to the online books and websites are refreshed several times a day, all other
figures once a day; the count of the current day is not final. Sources:</p>
<ul>{sources}</ul>
<p>PyPI history covers the last 180 days before tracking began; GitHub traffic is kept for 14 days by GitHub and
is accumulated here from the first collection onwards.</p>
</div></footer>
<script type="application/json" id="chart-data">{chart_json}</script>
<script src="{PLOTLY}" charset="utf-8"></script>
<script>{JS}</script>
</body>
</html>
"""


def build(data_dir: Path, out_dir: Path, cfg: dict, build_date: dt.date | None = None) -> Path:
    out_dir.mkdir(parents=True, exist_ok=True)
    page = render(data_dir, cfg, build_date)
    out = out_dir / "index.html"
    out.write_text(page, encoding="utf-8")
    (out_dir / ".nojekyll").touch()
    return out


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--data-dir", default=str(ROOT / "data"))
    ap.add_argument("--out", default=str(ROOT / "docs"))
    ap.add_argument("--config", default=str(ROOT / "config.yaml"))
    args = ap.parse_args(argv)
    try:
        cfg = yaml.safe_load(Path(args.config).read_text(encoding="utf-8")) or {}
    except FileNotFoundError:
        cfg = {}
    out = build(Path(args.data_dir), Path(args.out), cfg)
    print(f"dashboard written to {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
