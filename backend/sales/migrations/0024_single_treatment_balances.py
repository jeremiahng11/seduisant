"""Treatments bought once on a sale with no booking now wait in the client's balance. Backfill earlier sales."""
from django.db import migrations


def forward(apps, schema_editor):
    from django.db import transaction
    from sales.models import Invoice
    from sales.services import issue_service_sessions
    qs = (Invoice.objects.filter(status__in=["UNPAID", "PAID"], client__isnull=False, appointment__isnull=True,
                                 lines__item_type="SERVICE", lines__qty=1)
          .exclude(channel="APP").distinct())
    for inv in qs.iterator():
        with transaction.atomic():
            issue_service_sessions(inv, None)


class Migration(migrations.Migration):
    dependencies = [("sales", "0023_invoice_backdated"), ("people", "0017_balance_adjustment"),
                    ("bookings", "0004_therapist_pending")]
    operations = [migrations.RunPython(forward, migrations.RunPython.noop)]
