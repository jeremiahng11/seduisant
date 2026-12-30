from django.db import migrations

BANKS = ["Maybank", "CIMB Bank", "Public Bank", "RHB Bank", "Hong Leong Bank", "AmBank", "Bank Islam", "Bank Rakyat",
         "BSN", "Affin Bank", "Alliance Bank", "OCBC Bank", "UOB", "HSBC Bank", "Standard Chartered", "Bank Muamalat",
         "Agrobank", "MBSB Bank", "Al Rajhi Bank", "Kuwait Finance House", "DBS (Singapore)"]
PREFIX = {"AMB": "AmBank", "MBB": "Maybank", "PBB": "Public Bank", "CIMB": "CIMB Bank", "SG DBS": "DBS (Singapore)"}

# name, kind, active  — from the previous system's list; HQ can change any of them
TYPES = [
    ("CASH", "CASH", True), ("CREDIT CARD", "CARD", True), ("DEBIT CARD", "CARD", True),
    ("AMB CREDIT", "CARD", True), ("MBB CREDIT", "CARD", True),
    ("AMB 6MTH", "INSTALMENT", True), ("AMB 12MTH", "INSTALMENT", True),
    ("MBB 6MTH", "INSTALMENT", True), ("MBB 12MTH", "INSTALMENT", True),
    ("PBB 6MTH", "INSTALMENT", True), ("PBB 12MTH", "INSTALMENT", True),
    ("DCR 3MTH", "INSTALMENT", False), ("DCR 6MTH", "INSTALMENT", True), ("DCR 12MTH", "INSTALMENT", True),
    ("DCR 18MTH", "INSTALMENT", True), ("DCR 24MTH", "INSTALMENT", True), ("DCR 36MTH", "INSTALMENT", True),
    ("PL 3MTH", "INSTALMENT", True), ("PL 6MTH", "INSTALMENT", True), ("PL 12MTH", "INSTALMENT", True),
    ("PL 18MTH", "INSTALMENT", True), ("PL 24MTH", "INSTALMENT", True), ("PL 36MTH", "INSTALMENT", True),
    ("ATOME 3MTH", "BNPL", True), ("ATOME 6MTH", "BNPL", True), ("ATOME 9MTH", "BNPL", True), ("ATOME 12MTH", "BNPL", True),
    ("AMB QR", "EWALLET", True), ("CIMB DUIT NOW", "EWALLET", False), ("CIMB TNG", "EWALLET", False),
    ("MAE", "EWALLET", True), ("TNGO", "EWALLET", True), ("FAVEPAY", "EWALLET", True),
    ("ONLINE TRANSACTION", "BANK", True), ("SG DBS", "BANK", True), ("CHEQUE", "CHEQUE", True),
    ("BEAUTI PASS", "OTHER", True), ("CREDIT VOUCHER", "OTHER", True), ("LR POINTS", "OTHER", True),
    ("ROOM CHARGE", "OTHER", True),
]


def seed(apps, schema_editor):
    import re
    Bank, PT = apps.get_model("sales", "Bank"), apps.get_model("sales", "PaymentType")
    banks = {}
    for i, n in enumerate(BANKS):
        banks[n] = Bank.objects.get_or_create(name=n, defaults={"sort": i})[0]
    for i, (name, kind, active) in enumerate(TYPES):
        m = re.search(r"(\d+)MTH", name)
        bank = next((banks[b] for p, b in PREFIX.items() if name.startswith(p + " ") or name == p), None)
        PT.objects.get_or_create(name=name, defaults={"kind": kind, "active": active, "sort": i,
                                                      "months": int(m.group(1)) if m else None, "bank": bank})


class Migration(migrations.Migration):
    dependencies = [("sales", "0015_payment_types")]
    operations = [migrations.RunPython(seed, migrations.RunPython.noop)]
