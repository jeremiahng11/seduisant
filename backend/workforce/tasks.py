from celery import shared_task

from workforce import services


@shared_task
def roll_over_leave_entitlements():
    return services.roll_over_entitlements()
