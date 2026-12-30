"""EN | 中文: the person's language decides push notifications, the notification list and the PDFs."""
import json
import os

import pytest

pytestmark = pytest.mark.django_db
ROOT = os.path.dirname(os.path.dirname(os.path.dirname(__file__)))


def test_dictionary_in_step_with_the_screens():
    a = json.load(open(os.path.join(ROOT, "backend", "core", "zh.json"), encoding="utf-8"))
    b = json.load(open(os.path.join(ROOT, "web", "src", "zh.json"), encoding="utf-8"))
    c = json.load(open(os.path.join(ROOT, "app", "src", "zh.json"), encoding="utf-8"))
    assert a == b == c


def test_language_setting_and_notification_list(api, tess):
    from core.notify import notify
    notify(tess, "booking_confirmed", "You're confirmed!", "Fri 02 Jan, 02:00 PM at JB Austin Perdana")
    assert api(tess).get("/api/me").data["language"] == "en"
    assert api(tess).post("/api/me/language", {"language": "fr"}, format="json").status_code == 400
    assert api(tess).post("/api/me/language", {"language": "zh"}, format="json").data["language"] == "zh"
    r = api(tess).get("/api/notifications").data
    rows = r["results"] if isinstance(r, dict) else r
    n = rows[0]
    assert n["title"] == "预约成功！" and n["body"] == "周五 1月2日, 下午02:00 · JB Austin Perdana"


def test_push_in_her_language(tess, monkeypatch):
    from core import push, tasks
    from core.notify import notify
    sent = []
    monkeypatch.setattr(push, "send_to_user", lambda u, t, b, **k: sent.append((t, b)) or 1)
    tess.language = "zh"
    tess.save()
    n = notify(tess, "invoice", "Instalment received", "RM 500.00 for INV-1. Balance RM 1,488.00.")
    tasks.deliver_notification(n.pk)
    assert sent[-1] == ("已收到分期付款", "已收 RM 500.00（INV-1）。余额 RM 1,488.00。")


def test_pdfs_in_chinese(api, frontdesk, owner, jb, svc):
    inv = api(frontdesk).post("/api/invoices", {"outlet": jb.pk, "lines": [{"item_type": "SERVICE", "item_id": svc["FC-024"].pk, "qty": 1}]},
                              format="json").data
    from sales.invoice_pdf import render
    from sales.models import Invoice
    i = Invoice.objects.get(pk=inv["id"])
    en, zh = render(i), render(i, "zh")
    assert en[:4] == zh[:4] == b"%PDF" and en != zh
    r = api(frontdesk).get(f"/api/invoices/{inv['id']}/pdf", {"lang": "zh"})
    assert r.status_code == 200 and r.content[:4] == b"%PDF"
    from compensation.payslip_pdf import render as slip_pdf
    from compensation.models import Payslip
    from datetime import date
    from decimal import Decimal as D
    from compensation.models import SalaryProfile
    SalaryProfile.objects.update_or_create(staff=frontdesk.staff_profile, defaults=dict(basic_salary=D("2600"), effective_from=date(2026, 1, 1)))
    api(owner).post("/api/payroll/run", {"year": 2026, "month": 11}, format="json")
    p = Payslip.objects.filter(year=2026, month=11).first()
    assert slip_pdf(p, "zh")[:4] == b"%PDF"
