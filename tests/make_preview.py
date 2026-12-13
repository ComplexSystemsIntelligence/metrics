#!/usr/bin/env python3
"""Render the dashboard from simulated fixture data (offline) for a visual check.

    python tests/make_preview.py /tmp/preview
"""
import sys
from pathlib import Path

import yaml

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE.parent), str(HERE)]

import build_dashboard  # noqa: E402
from fakes import build_sample  # noqa: E402

out = Path(sys.argv[1] if len(sys.argv) > 1 else "/tmp/preview")
cfg = yaml.safe_load((HERE.parent / "config.yaml").read_text(encoding="utf-8"))
data = out / "data"
build_sample(data, cfg, days=35)
print(build_dashboard.build(data, out, cfg))
