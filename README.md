# Readership and download monitor

A small, self-maintaining monitor for the books, Python packages and website of
the Complex Systems Intelligence group. A GitHub Actions workflow is due every
hour. Once a day it collects download and readership figures from nine
sources and checks that every GitHub Pages site is actually measured; in
between it refreshes only the visit counts from GoatCounter
(`collect.py --auto`). The figures are stored as tidy CSV files in `data/` and
rendered into a static dashboard in `docs/`, which GitHub Pages serves. GitHub
starts scheduled runs late and drops most of them, so expect a few updates a
day; the first run after a missed daily collection makes up for it.

Nothing is hard-coded per product: every run lists the public repositories of
the `ComplexSystemsIntelligence` account (forks and this `metrics` repository
are skipped), so a new package or book appears on the dashboard by itself.

## What is collected

| Source | Needs | What is stored |
|---|---|---|
| `github_public` | nothing (uses the workflow's `GITHUB_TOKEN`) | Daily snapshot of stars, forks, watchers and open issues per repository; download counter of every release asset, classified as book PDF, book EPUB, wheel, source distribution or other |
| `github_traffic` | secret `GH_TRAFFIC_TOKEN` | Daily views and clones (count and unique visitors) per repository; 14-day referrer and popular-path totals as a daily snapshot |
| `pypi` | nothing | Daily downloads without mirrors from pypistats.org for every repository that exists on PyPI **and whose PyPI metadata points back to the group** (repository/docs URL or author e-mail; see `pypi.owner_markers`), so same-named projects of other people are not counted. Names not yet on PyPI are re-checked daily. The first run back-fills about 180 days |
| `conda` | nothing | Lifetime conda-forge download total per package, as a daily snapshot |
| `zenodo` | nothing | Views, unique views, downloads and unique downloads (this version and all versions) of every Zenodo record matching the search query, mapped to repositories |
| `goatcounter` | secrets `GOATCOUNTER_SITE`, `GOATCOUNTER_TOKEN` | Daily visits per book page (the last days are re-read every run) and daily referrers |
| `ga4` | secret `GOOGLE_SA_JSON`, variable `GA4_PROPERTY_ID` | abonyilab.com: daily users, page views and sessions; views per page; sessions per source; users per country; outbound clicks and file downloads per link |
| `search_console` | secret `GOOGLE_SA_JSON`, variable `GSC_SITE_URL` | abonyilab.com and every property in `search_console.sites` (by default the GitHub Pages portal): daily Google clicks, impressions and average position, per search query and per page. A property the service account cannot read is skipped |
| `tracking` | nothing | Daily check of the start page of every GitHub Pages site for the GoatCounter and GA4 snippets; the dashboard flags sites whose visits are not measured yet |
| `youtube` | secret `YOUTUBE_API_KEY` | Daily snapshot of subscribers and of the views, likes and comments of every public video on the channel |

Each source is independent. If a secret is missing the source is skipped; if
an API fails it is logged and the others continue. The run always exits
successfully, so a broken source never blocks the daily update.

### Storage format

`data/<source>.csv` uses one tidy long format:

```
date,source,item,dim,metric,value
2026-12-12,pypi,fuzzyclust,,downloads,14
2026-12-13,github_public,fuzzyclust,v1.0/fuzzyclust-1.0-book.pdf,downloads_book_pdf,214
```

Rows are upserted on `(date, source, item, dim, metric)`, so overlapping API
windows replace rather than duplicate values. Files are kept sorted to give
small, readable diffs. Additional files:

* `data/catalog.json` – discovered products with their type (package, book, portal), PyPI and conda names and Zenodo records.
* `data/zenodo_records.json` – title, DOI and concept DOI of each Zenodo record.
* `data/youtube_videos.json` – title, publication date and presented product of each video.
* `data/cache/` – small caches (for example which repositories exist on PyPI).
* `data/last_run.json` – per-source status; `_run.date` is the day of the last full collection, `_run.partial` the time of the last visits-only refresh. For maintenance only, not shown on the dashboard.

## Setup

### 1. Create the repository and enable Pages

1. Create a public repository named `metrics` under `ComplexSystemsIntelligence` and push this code to `main`.
2. Settings → Pages → Build and deployment → Source: *Deploy from a branch*, Branch: `main`, folder `/docs`.
3. Settings → Actions → General → Workflow permissions: *Read and write permissions* (the workflow also requests `contents: write`).
4. Actions → *Collect metrics* → *Run workflow* to start the first collection. The dashboard appears at `https://complexsystemsintelligence.github.io/metrics/`.

Without any secrets the public sources (GitHub stars and release downloads,
PyPI, conda-forge and Zenodo) already work.

### 2. GitHub traffic: `GH_TRAFFIC_TOKEN`

The traffic API needs push-level access, which the workflow token does not
have for other repositories.

1. Signed in as `ComplexSystemsIntelligence`, open Settings → Developer settings → Personal access tokens → **Fine-grained tokens** → *Generate new token*.
2. Token name: `metrics-traffic`; expiration: the longest your policy allows (put a reminder in the calendar to renew it).
3. **Resource owner**: `ComplexSystemsIntelligence`.
4. **Repository access**: *All repositories* (so new repositories are included automatically).
5. **Permissions** → Repository permissions → **Administration: Read-only**. (Metadata: Read-only is added automatically.) Nothing else.
6. Generate and copy the token.
7. In the `metrics` repository: Settings → Secrets and variables → Actions → *New repository secret*, name `GH_TRAFFIC_TOKEN`, paste the token.

### 3. GoatCounter for the online books: `GOATCOUNTER_SITE`, `GOATCOUNTER_TOKEN`

1. Sign up at <https://www.goatcounter.com/signup> (free for non-commercial use). Choose a site code, for example `abonyilab`; the dashboard then lives at `https://abonyilab.goatcounter.com`.
2. Add the counting snippet to every book (see [`snippets/goatcounter.md`](snippets/goatcounter.md)); the helper `python tools/add_goatcounter.py <clone> --site abonyilab` does it for Quarto and Sphinx books.
3. In GoatCounter: user menu → *API* → *New API token*, tick **Read statistics**, save and copy the token.
4. Add two repository secrets: `GOATCOUNTER_SITE` = `abonyilab` (the site code only) and `GOATCOUNTER_TOKEN` = the token.

### 4. Google Analytics 4 and Search Console: `GOOGLE_SA_JSON`

abonyilab.com is a Google Sites page with GA4 (property `439259975`,
measurement ID `G-B8QKNVKRB9`). A Google Cloud service account reads both
Analytics and Search Console.

1. Open <https://console.cloud.google.com/>, create (or pick) a project, for example `abonyilab-metrics`.
2. APIs & Services → Library: enable **Google Analytics Data API** and **Google Search Console API**.
3. IAM & Admin → Service accounts → *Create service account*, name `metrics-reader`. No project roles are needed; click *Done*.
4. Open the service account → Keys → *Add key* → *Create new key* → JSON. A JSON file downloads; keep it private and delete it locally once stored as a secret.
5. Copy the service account e-mail (`metrics-reader@<project>.iam.gserviceaccount.com`).
6. Google Analytics → Admin → *Property access management* (property 439259975) → `+` → *Add users*: the service account e-mail, role **Viewer**.
7. Search Console → property `abonyilab.com` → Settings → *Users and permissions* → *Add user*: the service account e-mail, permission **Restricted**.
8. In the `metrics` repository add the secret `GOOGLE_SA_JSON` with the **entire content** of the JSON key file.
9. Optional repository variables (Settings → Secrets and variables → Actions → *Variables*): `GA4_PROPERTY_ID` (default `439259975`) and `GSC_SITE_URL` (default `sc-domain:abonyilab.com`; use `https://www.abonyilab.com/` if the Search Console property is a URL-prefix property).

Outbound clicks come from GA4 enhanced measurement (Admin → Data streams →
web stream → *Enhanced measurement*: *Outbound clicks* and *File downloads*
switched on). The collector reads the `click` and `file_download` events with
their `linkUrl`.

### 5. YouTube: `YOUTUBE_API_KEY`

1. In the same Google Cloud project: APIs & Services → Library → enable **YouTube Data API v3**.
2. APIs & Services → Credentials → *Create credentials* → *API key*. Under *API restrictions* allow only **YouTube Data API v3**; leave the application restriction at *None* (GitHub's runners have no fixed address).
3. Add the key to the `metrics` repository as the secret `YOUTUBE_API_KEY`.

## Configuration

`config.yaml` holds defaults and overrides:

* `github.exclude`, `github.extra_repos` – repositories to skip or to add (`owner/name`).
* `products.types`, `products.labels` – manual product type (`package`, `book`, `portal`) and display name.
* `pypi.extra`, `pypi.exclude`, `pypi.owner_markers` – extra PyPI names (`pypi_name: repo`, trusted without the ownership check), names to ignore, and the strings that identify the group's own PyPI projects.
* `search_console.sites` – further Search Console properties (grant the service account access in each).
* `tracking.extra_pages` – sub-pages to check for the snippets besides each site's start page.
* `conda.extra` – extra conda-forge names (`conda_name: repo`).
* `zenodo.query`, `zenodo.extra_queries` – Zenodo search queries.
* `goatcounter.path_map` – map unusual path prefixes to repositories.
* `goatcounter.sites` – websites outside GitHub Pages that report to the same GoatCounter account under a path prefix (for example `macroscope.abonyilab.com` under `/macroscope/`); each gets its own dashboard section and is left out of the book reads. With `total_only: true` the section shows one daily total and no figures per page (`balatonecho.abonyilab.com`).
* `youtube.handle`, `youtube.video_map` – channel, and manual video-to-repository mapping.
* `ga4`, `search_console` – property id, site URL and the number of days re-read each run.

## Running locally

```bash
python -m venv .venv && . .venv/bin/activate
pip install -r requirements-dev.txt
python collect.py              # uses the secrets present in the environment
python build_dashboard.py      # writes docs/index.html
pytest                         # offline tests with fixture data
python tests/make_preview.py /tmp/preview   # dashboard from simulated fixture data
```

## Known limitations

* **YouTube** reports only current totals, so the history starts on the first run. Watch time and traffic sources are not public and are not collected.
* **GitHub traffic** is only available for the last 14 days. History starts on the first run and is built up day by day; missed days older than two weeks cannot be recovered. Referrers and popular paths are 14-day totals, not daily values.
* **PyPI counts** include automated downloads (CI pipelines, dependency resolvers, security scanners). Mirrors are excluded, but the numbers are an upper bound on real users. pypistats.org keeps about 180 days, so "since tracking began" starts there.
* **conda-forge counts** are cached by anaconda.org and refreshed irregularly; daily differences can be zero for several days and then jump. Only the cumulative total is reliable.
* **Release asset counters** are lifetime totals; the dashboard derives weekly figures from consecutive daily snapshots, so the first week after setup shows totals but no weekly change.
* **Zenodo** statistics are updated by Zenodo with a delay of up to a day. Records are matched to repositories by GitHub URL or by the repository name in the title; unmatched records appear as separate rows.
* **GoatCounter** only counts pages that carry the snippet and visitors without content blockers that block it.
* **GA4 and Search Console**: Search Console data lag two to three days; GA4 "users" summed over days count returning visitors more than once.
