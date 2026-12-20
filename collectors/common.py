"""Shared helpers: HTTP client with polite retries, run context, row builder."""
from __future__ import annotations

import datetime as dt
import json
import logging
import os
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import requests

log = logging.getLogger("metrics")

USER_AGENT = "csi-metrics/1.0 (+https://github.com/ComplexSystemsIntelligence/metrics)"


class SourceSkipped(Exception):
    """Raised when a source is not configured (e.g. missing secret)."""


class NotFound(Exception):
    pass


class HTTP:
    """Small wrapper around requests with retry on 429/5xx and Retry-After."""

    def __init__(self, max_retries: int = 4, timeout: float = 30.0, backoff: float = 2.0):
        self.session = requests.Session()
        self.session.headers["User-Agent"] = USER_AGENT
        self.max_retries = max_retries
        self.timeout = timeout
        self.backoff = backoff

    def get_json(self, url: str, params: dict | None = None, headers: dict | None = None,
                 allow_404: bool = False) -> Any:
        last_exc: Exception | None = None
        for attempt in range(self.max_retries + 1):
            try:
                resp = self.session.get(url, params=params, headers=headers, timeout=self.timeout)
            except requests.RequestException as exc:  # network problem: retry
                last_exc = exc
                self._sleep(attempt, None)
                continue
            if resp.status_code == 404 and allow_404:
                return None
            if resp.status_code == 429 or resp.status_code >= 500:
                last_exc = requests.HTTPError(f"{resp.status_code} for {url}", response=resp)
                self._sleep(attempt, resp.headers.get("Retry-After"))
                continue
            resp.raise_for_status()
            if not resp.content:
                return None
            return resp.json()
        raise last_exc or RuntimeError(f"giving up on {url}")

    def get_text(self, url: str, headers: dict | None = None, allow_404: bool = False) -> str | None:
        last_exc: Exception | None = None
        for attempt in range(self.max_retries + 1):
            try:
                resp = self.session.get(url, headers=headers, timeout=self.timeout)
            except requests.RequestException as exc:
                last_exc = exc
                self._sleep(attempt, None)
                continue
            if resp.status_code == 404 and allow_404:
                return None
            if resp.status_code == 429 or resp.status_code >= 500:
                last_exc = requests.HTTPError(f"{resp.status_code} for {url}", response=resp)
                self._sleep(attempt, resp.headers.get("Retry-After"))
                continue
            resp.raise_for_status()
            return resp.text
        raise last_exc or RuntimeError(f"giving up on {url}")

    def _sleep(self, attempt: int, retry_after: str | None) -> None:
        if attempt >= self.max_retries:
            return
        wait = self.backoff * (2 ** attempt)
        if retry_after:
            try:
                wait = max(wait, min(float(retry_after), 120.0))
            except ValueError:
                pass
        log.info("retrying in %.0fs", wait)
        time.sleep(wait)


@dataclass
class Context:
    cfg: dict
    data_dir: Path
    today: dt.date
    http: Any
    env: dict = field(default_factory=lambda: dict(os.environ))
    sleep: Any = time.sleep
    repos: list[dict] = field(default_factory=list)      # discovered repositories
    catalog: dict = field(default_factory=dict)          # repo name -> product info
    google_factory: Any = None                           # injectable for tests

    def section(self, name: str) -> dict:
        return self.cfg.get(name) or {}

    def secret(self, name: str) -> str:
        return (self.env.get(name) or "").strip()

    @property
    def owner(self) -> str:
        return self.section("github").get("owner", "ComplexSystemsIntelligence")

    def product(self, name: str) -> dict:
        return self.catalog.setdefault(name, {"name": name})

    def repo_names(self) -> list[str]:
        return [r["name"] for r in self.repos]

    def iso(self, days_ago: int = 0) -> str:
        return (self.today - dt.timedelta(days=days_ago)).isoformat()

    # small JSON state files under data/cache/
    def load_state(self, name: str) -> dict:
        p = self.data_dir / "cache" / f"{name}.json"
        try:
            return json.loads(p.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}

    def save_state(self, name: str, obj: dict) -> None:
        p = self.data_dir / "cache" / f"{name}.json"
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps(obj, indent=1, sort_keys=True, ensure_ascii=False) + "\n", encoding="utf-8")


def row(date, source: str, item: str, metric: str, value, dim: str = "") -> dict:
    return {"date": str(date)[:10], "source": source, "item": item or "",
            "dim": dim or "", "metric": metric, "value": value}


def norm_name(name: str) -> str:
    """PEP 503-style normalisation used to match repo names and package names."""
    import re
    return re.sub(r"[-_.]+", "-", (name or "").lower()).strip("-")
