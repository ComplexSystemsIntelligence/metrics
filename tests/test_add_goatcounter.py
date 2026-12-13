import sys
from pathlib import Path

import pytest
import yaml

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import add_goatcounter as agc  # noqa: E402

SNIP = agc.snippet("abonyilab")

CASES = {
    "no_format": "project:\n  type: book\nbook:\n  title: Adatbányászat\n",
    "html_block": "project:\n  type: book\nformat:\n  html:\n    theme: cosmo\n    toc: true\n  pdf:\n    documentclass: scrreprt\n",
    "html_default": "format:\n  html: default\n  pdf: default\n",
    "inline": "project:\n  type: website\nformat: html\n",
    "only_pdf": "format:\n  pdf:\n    documentclass: book\n",
    "existing_file": "format:\n  html:\n    include-in-header: analytics.html\n    theme: cosmo\n",
    "existing_list": "format:\n  html:\n    include-in-header:\n      - analytics.html\n      - text: |\n          <meta name=x>\n    toc: true\n",
    "existing_text": "format:\n  html:\n    include-in-header:\n      text: |\n        <meta name=\"x\" content=\"y\">\n    toc: true\n",
    "four_spaces": "format:\n    html:\n        theme: cosmo\n",
}


def headers(text):
    hdr = yaml.safe_load(text)["format"]["html"]["include-in-header"]
    return hdr if isinstance(hdr, list) else [hdr]


@pytest.mark.parametrize("name", sorted(CASES))
def test_quarto_patch_valid_and_idempotent(name):
    original = CASES[name]
    new = agc.patch_quarto_text(original, "abonyilab")
    hdrs = headers(new)
    assert any(isinstance(h, dict) and SNIP in h.get("text", "") for h in hdrs), new
    assert agc.patch_quarto_text(new, "abonyilab") == new
    before = yaml.safe_load(original) or {}
    after = yaml.safe_load(new)
    for k, v in before.items():
        if k != "format":
            assert after[k] == v
    if isinstance(before.get("format"), dict):
        for fmt, opts in before["format"].items():
            if isinstance(opts, dict):
                for k, v in opts.items():
                    if k != "include-in-header":
                        assert after["format"][fmt][k] == v, (fmt, k)
            elif fmt != "html":
                assert after["format"][fmt] == opts
    # existing header includes are preserved
    if name == "existing_file":
        assert "analytics.html" in hdrs
    if name == "existing_list":
        assert "analytics.html" in hdrs and {"text": "<meta name=x>\n"} in hdrs
    if name == "existing_text":
        assert any(isinstance(h, dict) and 'content="y"' in h.get("text", "") for h in hdrs)


def test_cli_quarto_and_sphinx(tmp_path, capsys):
    q = tmp_path / "book"
    q.mkdir()
    (q / "_quarto.yml").write_text(CASES["html_block"])
    assert agc.main([str(q), "--site", "abonyilab"]) == 0
    text = (q / "_quarto.yml").read_text()
    assert text.count(agc.MARKER) == 1
    assert agc.main([str(q), "--site", "abonyilab"]) == 0
    assert (q / "_quarto.yml").read_text() == text
    assert "already present" in capsys.readouterr().out

    s = tmp_path / "pkg"
    (s / "docs").mkdir(parents=True)
    (s / "docs" / "conf.py").write_text("project = 'fuzzyclust'\nhtml_js_files = ['custom.js']\n")
    assert agc.main([str(s), "--site", "abonyilab"]) == 0
    assert agc.main([str(s), "--site", "abonyilab"]) == 0
    conf = (s / "docs" / "conf.py").read_text()
    assert conf.count(agc.MARKER) == 1
    ns: dict = {}
    exec(conf, ns)
    assert ns["html_js_files"][0] == "custom.js"
    src, attrs = ns["html_js_files"][1]
    assert src == "https://gc.zgo.at/count.js" and attrs["data-goatcounter"] == "https://abonyilab.goatcounter.com/count"


def test_cli_dry_run_and_unknown(tmp_path):
    q = tmp_path / "book"
    q.mkdir()
    (q / "_quarto.yml").write_text(CASES["no_format"])
    assert agc.main([str(q), "--site", "abonyilab", "--dry-run"]) == 0
    assert (q / "_quarto.yml").read_text() == CASES["no_format"]
    empty = tmp_path / "empty"
    empty.mkdir()
    assert agc.main([str(empty), "--site", "abonyilab"]) == 1
