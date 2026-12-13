# GoatCounter snippet for the online books

GoatCounter counts page visits of the books published on GitHub Pages
(`https://complexsystemsintelligence.github.io/<repo>/`). One GoatCounter site
is enough for every book: the page path (`/fuzzyclust/...`,
`/adatbanyaszat/...`) tells the collector which repository a visit belongs to.

Replace `GOATCOUNTER_SITE` with your site code (for example `abonyilab`):

```html
<script data-goatcounter="https://GOATCOUNTER_SITE.goatcounter.com/count" async src="//gc.zgo.at/count.js"></script>
```

GoatCounter sets no cookies and stores no personal data, so no cookie banner
is needed.

## Automatic insertion

From a local clone of a book or package repository:

```bash
python tools/add_goatcounter.py ~/src/fuzzyclust --site abonyilab --dry-run   # preview
python tools/add_goatcounter.py ~/src/fuzzyclust --site abonyilab             # write
```

The script detects Quarto (`_quarto.yml`) or Sphinx (`conf.py` in the root,
`docs/`, `docs/source/` or `doc/`), inserts the snippet once, and leaves the
file unchanged if the snippet is already there. Commit and push in the book
repository afterwards; the next Pages build starts counting.

## Quarto by hand

Add the snippet under `format: html:` in `_quarto.yml`:

```yaml
format:
  html:
    include-in-header:
      text: |
        <script data-goatcounter="https://GOATCOUNTER_SITE.goatcounter.com/count" async src="//gc.zgo.at/count.js"></script>
```

If `include-in-header` already exists, turn it into a list and add the
snippet as another item:

```yaml
format:
  html:
    include-in-header:
      - analytics.html
      - text: |
          <script data-goatcounter="https://GOATCOUNTER_SITE.goatcounter.com/count" async src="//gc.zgo.at/count.js"></script>
```

## Sphinx by hand

Either load the script through `conf.py` (Sphinx 1.8 or newer passes the
attributes through to the `<script>` tag):

```python
html_js_files = [
    ("https://gc.zgo.at/count.js",
     {"async": "async", "data-goatcounter": "https://GOATCOUNTER_SITE.goatcounter.com/count"}),
]
```

or extend the theme layout in `_templates/layout.html` (make sure
`templates_path = ["_templates"]` is set in `conf.py`):

```html+jinja
{% extends "!layout.html" %}
{% block extrahead %}
  {{ super() }}
  <script data-goatcounter="https://GOATCOUNTER_SITE.goatcounter.com/count" async src="//gc.zgo.at/count.js"></script>
{% endblock %}
```

## Checking that it works

Open a book page, then look at the GoatCounter dashboard: the visit appears
within a minute. Visits from your own browser can be excluded in GoatCounter
under Settings, "Ignore IPs".
