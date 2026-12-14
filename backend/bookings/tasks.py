from celery import shared_task

from bookings import services


@shared_task
def release_unpaid():
    return services.release_unpaid()


@shared_task
def payment_reminders():
    return services.send_payment_reminders()


@shared_task
def flag_unconfirmed():
    return services.flag_unconfirmed()
