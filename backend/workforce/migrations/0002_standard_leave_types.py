from decimal import Decimal

from django.db import migrations

# code, name, paid, needs_document, default_days, prorates_commission
STANDARD = [
    ("AL", "Annual leave", True, False, "14", False),
    ("MC", "Medical leave (MC)", True, True, "14", True),
    ("UL", "Unpaid leave", False, False, "0", True),
    ("HL", "Hospitalisation leave", True, True, "60", False),
    ("EL", "Emergency leave", True, False, "3", False),
    ("ML", "Maternity leave", True, True, "98", False),
    ("PL", "Paternity leave", True, True, "7", False),
    ("OIL", "Off in-lieu", True, False, "0", False),
]


def create(apps, schema_editor):
    LeaveType = apps.get_model("workforce", "LeaveType")
    for code, name, paid, doc, days, prorate in STANDARD:
        LeaveType.objects.get_or_create(code=code, defaults=dict(
            name=name, paid=paid, needs_document=doc, default_days=Decimal(days), prorates_commission=prorate))


class Migration(migrations.Migration):
    dependencies = [("workforce", "0001_initial")]
    operations = [migrations.RunPython(create, migrations.RunPython.noop)]
