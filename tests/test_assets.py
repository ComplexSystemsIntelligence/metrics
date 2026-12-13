import pytest

from collectors.github_public import classify_asset


@pytest.mark.parametrize("name,kind", [
    ("fuzzyclust-1.0-book.pdf", "book_pdf"),
    ("Adatbanyaszat.PDF", "book_pdf"),
    ("fuzzyclust-1.0-book.epub", "book_epub"),
    ("fuzzyclust-1.0-py3-none-any.whl", "wheel"),
    ("fuzzyclust-1.0.tar.gz", "sdist"),
    ("graph_clust-0.2.1.tar.gz", "sdist"),
    ("adatbanyaszat-html.zip", "other"),
    ("checksums.txt", "other"),
    ("", "other"),
])
def test_classify_asset(name, kind):
    assert classify_asset(name) == kind
