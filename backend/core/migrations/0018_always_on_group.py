from django.db import migrations


def add(apps, schema_editor):
    G = apps.get_model("core", "AccessGroup")
    G.objects.get_or_create(name="Always on (no clock-in)", defaults={
        "description": "Outlet staff / managers who can use the app without clocking in",
        "caps": ["duty.always_on"]})


class Migration(migrations.Migration):
    dependencies = [("core", "0017_user_session_version")]
    operations = [migrations.RunPython(add, migrations.RunPython.noop)]
