from django.db import migrations


def add_group(apps, schema_editor):
    AccessGroup = apps.get_model("core", "AccessGroup")
    AccessGroup.objects.get_or_create(name="Payroll", defaults={
        "description": "Finance people who run payroll: salaries, payslips and commission payouts. Owner only.",
        "caps": ["payroll.view", "payroll.manage"]})


class Migration(migrations.Migration):
    dependencies = [("core", "0007_accounts_label")]
    operations = [migrations.RunPython(add_group, migrations.RunPython.noop)]
