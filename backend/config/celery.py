import os

from celery import Celery
from celery.schedules import crontab
from celery.signals import task_postrun

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings")
app = Celery("seduisant")
app.config_from_object("django.conf:settings", namespace="CELERY")
app.autodiscover_tasks()

app.conf.beat_schedule = {
    "prune-api-log": {"task": "core.tasks.prune_api_log", "schedule": crontab(hour=3, minute=40)},
    "einvoice-refresh": {"task": "sales.tasks.refresh_einvoices", "schedule": crontab(minute="*/10")},
    "rotate-pins": {"task": "core.tasks.rotate_daily_pins", "schedule": crontab(hour=0, minute=0)},
    "deactivate-leavers": {"task": "core.tasks.deactivate_leavers", "schedule": crontab(hour=0, minute=5)},
    "auto-fill-roster": {"task": "core.tasks.auto_fill_roster", "schedule": crontab(hour=0, minute=20)},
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


# Every background job run is recorded in the API log (method JOB) with its outcome and duration.
import time as _time  # noqa: E402

from celery.signals import task_postrun, task_prerun  # noqa: E402

_started = {}


@task_prerun.connect
def _job_start(task_id=None, **_):
    _started[task_id] = _time.monotonic()


@task_postrun.connect
def _job_done(task_id=None, task=None, state=None, retval=None, **_):
    from core.middleware import log_job
    ms = int((_time.monotonic() - _started.pop(task_id, _time.monotonic())) * 1000)
    if task is not None and task.name != "core.tasks.prune_api_log":
        log_job(task.name, 200 if state == "SUCCESS" else 500, ms,
                {"result": str(retval)[:200]} if state == "SUCCESS" and retval is not None else {"state": state})
