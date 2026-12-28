import os

from celery import Celery
from celery.schedules import crontab
from celery.signals import task_postrun

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings")
app = Celery("seduisant")
app.config_from_object("django.conf:settings", namespace="CELERY")
app.autodiscover_tasks()

app.conf.beat_schedule = {
    "einvoice-refresh": {"task": "sales.tasks.refresh_einvoices", "schedule": crontab(minute="*/10")},
    "rotate-pins": {"task": "core.tasks.rotate_daily_pins", "schedule": crontab(hour=0, minute=0)},
    "release-unpaid": {"task": "bookings.tasks.release_unpaid", "schedule": 60.0},
    "payment-reminders": {"task": "bookings.tasks.payment_reminders", "schedule": crontab(minute="*/15")},
    "staff-upcoming": {"task": "bookings.tasks.remind_staff_upcoming", "schedule": crontab(minute="*/5")},
    "staff-digest": {"task": "bookings.tasks.staff_daily_digest", "schedule": crontab(hour=8, minute=0)},
    "leave-rollover": {"task": "workforce.tasks.roll_over_leave_entitlements", "schedule": crontab(month_of_year=1, day_of_month=1, hour=0, minute=10)},
    "flag-unconfirmed": {"task": "bookings.tasks.flag_unconfirmed", "schedule": crontab(minute="*/10")},
    "monthly-commission": {"task": "compensation.tasks.compute_last_month", "schedule": crontab(hour=2, minute=0, day_of_month=1)},
}


@task_postrun.connect
def audit_system_job(sender=None, task=None, retval=None, state=None, **kwargs):
    """Scheduled jobs that changed something (released bookings, rotated PINs, ...) go in the audit trail as 'System'."""
    if state != "SUCCESS" or not retval or task is None or task.name.startswith(("core.tasks.deliver", "core.tasks.send")):
        return
    from core import audit
    audit.log("system." + task.name.split(".")[-1], entity="job", after={"result": retval})
