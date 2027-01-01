from django.db import migrations


def add(apps, schema_editor):
    P = apps.get_model("compensation", "CommissionPlan")
    if not P.objects.filter(staff__isnull=True).exists():
        P.objects.create(staff=None, active=True)        # 2.5% / 5%, Rate B 1% / 1.5% / 1.8%, SP 2.5% below target


class Migration(migrations.Migration):
    dependencies = [("compensation", "0006_commission_plan")]
    operations = [migrations.RunPython(add, migrations.RunPython.noop)]
