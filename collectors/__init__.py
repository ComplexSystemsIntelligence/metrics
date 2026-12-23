"""One module per data source. Each exposes NAME and collect(ctx) -> rows."""
from . import conda, ga4, github_public, github_traffic, goatcounter, pypi, search_console, tracking, youtube, zenodo

# Order matters: pypi fills the catalog used by conda and youtube.
ALL = [github_public, github_traffic, pypi, conda, zenodo, goatcounter, ga4, search_console, tracking, youtube]
