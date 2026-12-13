#!/usr/bin/env python3
"""Insert the GoatCounter snippet into a local clone of a Quarto or Sphinx book.

Usage:
    python tools/add_goatcounter.py PATH/TO/CLONE --site abonyilab [--dry-run]

* Quarto (``_quarto.yml``): adds ``format: html: include-in-header: text: |``
  with the snippet.
* Sphinx (``conf.py``): appends an ``html_js_files`` entry that loads the
  GoatCounter script with its ``data-goatcounter`` attribute.

The script is idempotent: running it twice changes nothing. It does not
commit or push; review the diff, then commit in the book repository.
"""
from __future__ import annotations

import argparse
import os
import re
import sys
from pathlib import Path

MARKER = "gc.zgo.at/count.js"


def snippet(site: str) -> str:
    return (f'<script data-goatcounter="https://{site}.goatcounter.com/count" '
            f'async src="//gc.zgo.at/count.js"></script>')


# ----------------------------------------------------------------------------- Quarto
def _indent(line: str) -> int:
    return len(line) - len(line.lstrip(" "))


def _block_end(lines: list[str], start: int) -> int:
    """Index after the block whose header is lines[start]."""
    base = _indent(lines[start])
    i = start + 1
    while i < len(lines):
        ln = lines[i]
        if ln.strip() and not ln.lstrip().startswith("#") and _indent(ln) <= base:
            break
        i += 1
    return i


def _child_indent(lines: list[str], start: int, end: int, default: int) -> int:
    for ln in lines[start + 1:end]:
        if ln.strip() and not ln.lstrip().startswith("#"):
            return _indent(ln)
    return default


def _header_block(ind: int, site: str) -> list[str]:
    pad, step = " " * ind, "  "
    return [f"{pad}include-in-header:", f"{pad}{step}text: |", f"{pad}{step}{step}{snippet(site)}"]


def patch_quarto_text(text: str, site: str) -> str:
    if MARKER in text:
        return text
    lines = text.splitlines()
    fmt = next((i for i, ln in enumerate(lines) if re.match(r"^format:\s*(#.*)?$", ln)), None)
    if fmt is None:
        inline = next((i for i, ln in enumerate(lines) if re.match(r"^format:\s*\S", ln)), None)
        if inline is not None:  # e.g. "format: html"
            value = lines[inline].split(":", 1)[1].strip()
            if value.split()[0] != "html":
                raise ValueError("unsupported inline format value: " + value)
            lines[inline:inline + 1] = ["format:", "  html:"] + _header_block(4, site)
        else:
            if lines and lines[-1].strip():
                lines.append("")
            lines += ["format:", "  html:"] + _header_block(4, site)
        return "\n".join(lines) + "\n"
    end = _block_end(lines, fmt)
    ci = _child_indent(lines, fmt, end, 2)
    html_i = next((i for i in range(fmt + 1, end)
                   if _indent(lines[i]) == ci and re.match(r"^\s*html:\s*(\S.*)?$", lines[i])), None)
    if html_i is None:
        lines[fmt + 1:fmt + 1] = [" " * ci + "html:"] + _header_block(ci * 2, site)
        return "\n".join(lines) + "\n"
    rest = lines[html_i].split(":", 1)[1].strip()
    if rest and not rest.startswith("#"):  # "html: default"
        lines[html_i] = " " * ci + "html:"
        lines[html_i + 1:html_i + 1] = _header_block(ci * 2, site)
        return "\n".join(lines) + "\n"
    hend = _block_end(lines, html_i)
    hci = _child_indent(lines, html_i, hend, ci * 2)
    inc = next((i for i in range(html_i + 1, hend)
                if _indent(lines[i]) == hci and lines[i].strip().startswith("include-in-header:")), None)
    if inc is None:
        lines[html_i + 1:html_i + 1] = _header_block(hci, site)
        return "\n".join(lines) + "\n"
    value = lines[inc].split(":", 1)[1].strip()
    iend = _block_end(lines, inc)
    pad = " " * (hci + 2)
    if value and not value.startswith("#"):  # include-in-header: file.html
        lines[inc:inc + 1] = [" " * hci + "include-in-header:", f"{pad}- {value}", f"{pad}- text: |",
                              f"{pad}    {snippet(site)}"]
        return "\n".join(lines) + "\n"
    first = next((ln for ln in lines[inc + 1:iend] if ln.strip()), "")
    if first.lstrip().startswith("-"):  # already a list: append an item
        lpad = " " * _indent(first)
        lines[iend:iend] = [f"{lpad}- text: |", f"{lpad}    {snippet(site)}"]
        return "\n".join(lines) + "\n"
    # mapping form (text:/file:) -> turn into a list holding the old mapping and the snippet
    old = [ln for ln in lines[inc + 1:iend]]
    shift = hci + 4 - _indent(first) if first else 0
    moved = []
    for j, ln in enumerate(old):
        if not ln.strip():
            moved.append(ln)
            continue
        body = " " * (_indent(ln) + shift) + ln.lstrip()
        moved.append(body)
    if moved:
        moved[0] = f"{pad}- " + moved[0].lstrip()
    lines[inc + 1:iend] = moved + [f"{pad}- text: |", f"{pad}    {snippet(site)}"]
    return "\n".join(lines) + "\n"


def patch_quarto(path: Path, site: str, dry_run: bool) -> str:
    text = path.read_text(encoding="utf-8")
    if MARKER in text:
        return "already present"
    new = patch_quarto_text(text, site)
    try:
        import yaml
        data = yaml.safe_load(new)
        hdr = data["format"]["html"]["include-in-header"]
        if MARKER not in repr(hdr):
            raise ValueError("snippet not found after patch")
    except ImportError:
        pass
    except Exception as exc:  # noqa: BLE001
        raise SystemExit(f"Could not patch {path} safely ({exc}). Add the snippet by hand, see snippets/goatcounter.md.")
    if not dry_run:
        path.write_text(new, encoding="utf-8")
    return "added"


# ----------------------------------------------------------------------------- Sphinx
def sphinx_block(site: str) -> str:
    return (
        "\n# GoatCounter page-view counter (added by add_goatcounter.py)\n"
        "html_js_files = list(globals().get(\"html_js_files\", [])) + [\n"
        f"    (\"https://{MARKER}\", {{\"async\": \"async\", "
        f"\"data-goatcounter\": \"https://{site}.goatcounter.com/count\"}}),\n"
        "]\n"
    )


def patch_sphinx(path: Path, site: str, dry_run: bool) -> str:
    text = path.read_text(encoding="utf-8")
    if MARKER in text:
        return "already present"
    new = text.rstrip("\n") + "\n" + sphinx_block(site)
    compile(new, str(path), "exec")
    if not dry_run:
        path.write_text(new, encoding="utf-8")
    return "added"


def find_sphinx_conf(root: Path) -> Path | None:
    for rel in ("conf.py", "docs/conf.py", "docs/source/conf.py", "doc/conf.py", "doc/source/conf.py",
                "source/conf.py", "book/conf.py"):
        p = root / rel
        if p.exists():
            return p
    return None


def detect(root: Path) -> tuple[str, Path] | None:
    for rel in ("_quarto.yml", "_quarto.yaml", "book/_quarto.yml", "docs/_quarto.yml"):
        p = root / rel
        if p.exists():
            return "quarto", p
    conf = find_sphinx_conf(root)
    if conf:
        return "sphinx", conf
    return None


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("path", help="local clone of the book or package repository")
    ap.add_argument("--site", default=os.environ.get("GOATCOUNTER_SITE", ""),
                    help="GoatCounter site code, e.g. abonyilab (default: $GOATCOUNTER_SITE)")
    ap.add_argument("--dry-run", action="store_true", help="show what would change without writing")
    args = ap.parse_args(argv)
    if not re.fullmatch(r"[a-z0-9][a-z0-9-]*", args.site or ""):
        ap.error("--site must be a GoatCounter site code such as 'abonyilab'")
    root = Path(args.path).expanduser().resolve()
    found = detect(root)
    if not found:
        print(f"{root}: no _quarto.yml or Sphinx conf.py found; nothing changed.")
        return 1
    kind, path = found
    result = (patch_quarto if kind == "quarto" else patch_sphinx)(path, args.site, args.dry_run)
    suffix = " (dry run)" if args.dry_run and result == "added" else ""
    print(f"{kind}: {path}: snippet {result}{suffix}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
