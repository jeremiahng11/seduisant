import logging

from celery import shared_task

log = logging.getLogger(__name__)


PRIVATE_KINDS = {"pin_sent", "security", "account", "payslip"}


@shared_task
def deliver_notification(notification_id):
    """Push the notification to the user's phones (Web Push). SMS / WhatsApp can be added here later."""
    from core.models import Notification
    from core.push import send_to_user
    n = Notification.objects.select_related("user").filter(pk=notification_id).first()
    if n:
        d = n.data or {}
        if n.user.role == "CLIENT":
            url = d.get("url") or (f"/bookings/{d['appointment']}" if d.get("appointment")
                                   else "/invoices" if n.kind in ("invoice", "refund") else "/")
        else:   # staff: open the staff app on the right tab (managers' booking alerts open the calendar)
            staff_desk = n.user.has_cap("bookings.all") or n.user.has_cap("bookings.outlet")
            url = d.get("url") or (
                f"/appointments?date={d.get('date', '')}&open={d['appointment']}" if d.get("appointment") and staff_desk
                else "/staff/day" if d.get("appointment") or n.kind.startswith("booking")
                else "/staff" if n.kind in ("clock", "clock_blocked")
                else "/staff/leave" if n.kind == "leave"
                else "/staff/payslips" if n.kind == "payslip"
                else "/approvals" if n.kind == "leave_request"
                else "/staff")
        # Never put codes or security details on a lock screen: the full text stays inside the app.
        body = "Open Séduisant to see it." if n.kind in PRIVATE_KINDS else n.body
        from core.i18n import tr
        lang = getattr(n.user, "language", "en")
        sent = send_to_user(n.user, tr(n.title, lang), tr(body, lang), url=url, tag=n.kind, notification_id=n.pk)
        log.info("notify user %s [%s] pushed to %s device(s)", n.user_id, n.kind, sent)


@shared_task
def rotate_daily_pins():
    from core.pins import rotate_all
    return {"outlets": rotate_all()}


@shared_task
def send_sms(phone, text):
    """Plug in an SMS / WhatsApp provider here (e.g. Twilio, MessageBird, a local MY gateway)."""
    log.info("sms to %s: %s", phone, text.split(":")[0])


@shared_task
def prune_api_log():
    """Keep the API call log for API_LOG_DAYS (default 365). The business audit trail is kept for ever."""
    import os
    from datetime import timedelta
    from django.utils import timezone
    from core.models import ApiRequestLog
    days = max(30, int(os.environ.get("API_LOG_DAYS", "365")))
    n, _ = ApiRequestLog.objects.filter(at__lt=timezone.now() - timedelta(days=days)).delete()
    return n


@shared_task
def deactivate_leavers():
    from core.user_delete import deactivate_leavers as run
    return run()


@shared_task
def auto_fill_roster():
    from people.work_hours import auto_fill_all
    return auto_fill_all()
