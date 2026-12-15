import logging

from celery import shared_task

log = logging.getLogger(__name__)


@shared_task
def deliver_notification(notification_id):
    """Hook for push (FCM/APNs), SMS and WhatsApp providers. Logs in development."""
    from core.models import Notification
    n = Notification.objects.select_related("user").filter(pk=notification_id).first()
    if n:
        log.info("notify %s [%s] %s", n.user.phone, n.kind, n.title)


@shared_task
def rotate_daily_pins():
    from core.pins import rotate_all
    return {"outlets": rotate_all()}


@shared_task
def send_sms(phone, text):
    """Plug in an SMS / WhatsApp provider here (e.g. Twilio, MessageBird, a local MY gateway)."""
    log.info("sms to %s: %s", phone, text.split(":")[0])
