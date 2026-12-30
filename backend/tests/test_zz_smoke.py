"""Smoke: every GET endpoint, as every role, must never answer 500."""
import re

import pytest
from django.urls import get_resolver

pytestmark = pytest.mark.django_db

SKIP = ("export", "pdf", "kiosk", "my-qr", "stream", "download", "payslips/", "template")


def _patterns():
    out = []

    def walk(ps, prefix=""):
        for p in ps:
            if hasattr(p, "url_patterns"):
                walk(p.url_patterns, prefix + str(p.pattern))
            else:
                out.append(prefix + str(p.pattern))
    walk(get_resolver().url_patterns)
    return out


def _concrete(pat):
    s = pat.replace("^", "").replace("$", "").replace("\\.(?P<format>[a-z0-9]+)/?", "")
    if "(?P<format>" in s or "<format>" in s or "<drf_format_suffix" in s:
        return None
    if not s.startswith("api/"):
        return None
    if re.search(r"\(\?P<|<\w+:\w+>|<\w+>", s):
        return None          # detail routes are checked separately
    return "/" + s.rstrip("?").replace("\\", "")


def test_no_500(api, owner, hq, manager, frontdesk, cindy, accounts, hr, tess):
    paths = sorted({p for p in (_concrete(x) for x in _patterns()) if p})
    bad = []
    for who in (owner, hq, manager, frontdesk, cindy, accounts, hr, tess):
        c = api(who)
        for p in paths:
            if any(k in p for k in SKIP):
                continue
            try:
                r = c.get(p)
            except Exception as e:      # noqa: BLE001
                bad.append((who.name, p, repr(e)[:160]))
                continue
            if r.status_code >= 500:
                bad.append((who.name, p, r.status_code))
    assert not bad, "\n".join(map(str, bad))


def test_detail_no_500(api, owner, manager, cindy, tess):
    """Open the first record of every list endpoint as different roles."""
    paths = sorted({p for p in (_concrete(x) for x in _patterns()) if p})
    bad = []
    c = api(owner)
    for p in paths:
        if any(k in p for k in SKIP) or p.count("/") > 3:
            continue
        r = c.get(p)
        if r.status_code != 200:
            continue
        data = getattr(r, "data", None)
        if data is None:
            continue
        rows = data.get("results") if isinstance(data, dict) else data
        if not isinstance(rows, list) or not rows or not isinstance(rows[0], dict) or "id" not in rows[0]:
            continue
        for who in (owner, manager, cindy, tess):
            try:
                rr = api(who).get(f"{p.rstrip('/')}/{rows[0]['id']}")
            except Exception as e:      # noqa: BLE001
                bad.append((who.name, p, repr(e)[:160]))
                continue
            if rr.status_code >= 500:
                bad.append((who.name, p, rr.status_code))
    assert not bad, "\n".join(map(str, bad))


def test_every_report_runs(api, owner, manager, accounts):
    from reports.base import REGISTRY
    bad = []
    for who in (owner, manager, accounts):
        for key in REGISTRY:
            r = api(who).get(f"/api/reports/{key}", {"from": "2026-01-01", "to": "2026-12-31"})
            if r.status_code >= 500:
                bad.append((who.name, key, r.status_code))
            if who is owner and r.status_code == 200:
                x = api(who).get(f"/api/reports/{key}/export", {"from": "2026-01-01", "to": "2026-12-31"})
                if x.status_code >= 500:
                    bad.append((who.name, key, "export", x.status_code))
    assert not bad, bad
