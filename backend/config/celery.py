import os

from celery import Celery
from celery.schedules import crontab

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings")
app = Celery("seduisant")
app.config_from_object("django.conf:settings", namespace="CELERY")
app.autodiscover_tasks()

app.conf.beat_schedule = {
    "rotate-pins": {"task": "core.tasks.rotate_daily_pins", "schedule": crontab(hour=0, minute=0)},
    "release-unpaid": {"task": "bookings.tasks.release_unpaid", "schedule": 60.0},
    "payment-reminders": {"task": "bookings.tasks.payment_reminders", "schedule": crontab(minute="*/15")},
    "flag-unconfirmed": {"task": "bookings.tasks.flag_unconfirmed", "schedule": crontab(minute="*/10")},
    "monthly-commission": {"task": "compensation.tasks.compute_last_month", "schedule": crontab(hour=2, minute=0, day_of_month=1)},
}
