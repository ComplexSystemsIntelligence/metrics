"""Thin wrappers around the Google client libraries (service-account auth).

Collectors only talk to ``GoogleClients`` through two methods that take and
return plain dicts, which keeps them testable with JSON fixtures.
"""
from __future__ import annotations

import json

from .common import Context, SourceSkipped

GA_SCOPE = "https://www.googleapis.com/auth/analytics.readonly"
GSC_SCOPE = "https://www.googleapis.com/auth/webmasters.readonly"


def _camel(key: str) -> str:
    head, *rest = key.split("_")
    return head + "".join(p[:1].upper() + p[1:] for p in rest)


def camelize(obj):
    if isinstance(obj, dict):
        return {_camel(k): camelize(v) for k, v in obj.items()}
    if isinstance(obj, list):
        return [camelize(v) for v in obj]
    return obj


class GoogleClients:
    def __init__(self, sa_info: dict):
        self.sa_info = sa_info
        self._ga = None
        self._gsc = None

    def _creds(self, scope: str):
        from google.oauth2 import service_account
        return service_account.Credentials.from_service_account_info(self.sa_info, scopes=[scope])

    def run_report(self, property_id: str, body: dict) -> dict:
        """GA4 Data API runReport; body uses the REST (camelCase) field names."""
        from google.analytics.data_v1beta import BetaAnalyticsDataClient
        from google.analytics.data_v1beta.types import RunReportRequest, RunReportResponse
        if self._ga is None:
            self._ga = BetaAnalyticsDataClient(credentials=self._creds(GA_SCOPE))
        req = RunReportRequest.from_json(json.dumps({**body, "property": f"properties/{property_id}"}))
        resp = self._ga.run_report(request=req)
        return camelize(RunReportResponse.to_dict(resp))

    def gsc_query(self, site_url: str, body: dict) -> dict:
        from googleapiclient.discovery import build
        if self._gsc is None:
            self._gsc = build("searchconsole", "v1", credentials=self._creds(GSC_SCOPE), cache_discovery=False)
        return self._gsc.searchanalytics().query(siteUrl=site_url, body=body).execute()


def _parse_sa(raw: str) -> dict:
    """Accept the key file's JSON, also when pasted base64-encoded or wrapped in quotes."""
    import base64
    text = raw.strip().lstrip("\ufeff")
    candidates = [text]
    if text[:1] in "\"'" and text[-1:] == text[:1]:
        candidates.append(text[1:-1].encode().decode("unicode_escape"))
    try:
        candidates.append(base64.b64decode(text, validate=False).decode("utf-8"))
    except Exception:  # noqa: BLE001
        pass
    for cand in candidates:
        try:
            info = json.loads(cand)
        except ValueError:
            continue
        if isinstance(info, dict) and info.get("type") == "service_account":
            return info
    # describe the shape only, never the content
    raise RuntimeError(
        "GOOGLE_SA_JSON is not a service-account key file "
        f"(length {len(text)}, starts with '{{': {text[:1] == '{'}, "
        f"mentions service_account: {'service_account' in text})")

def clients(ctx: Context):
    if ctx.google_factory is not None:
        return ctx.google_factory
    raw = ctx.secret("GOOGLE_SA_JSON")
    if not raw:
        raise SourceSkipped("GOOGLE_SA_JSON not set")
    info = _parse_sa(raw)
    ctx.google_factory = GoogleClients(info)
    return ctx.google_factory
