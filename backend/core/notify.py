from core.models import Notification


def notify(user, kind, title, body="", **data):
    """Store an in-app notification. Push / SMS / WhatsApp delivery is done by the worker (core.tasks)."""
    n = Notification.objects.create(user=user, kind=kind, title=title, body=body, data=data)
    try:
        from core.tasks import deliver_notification
        deliver_notification.delay(n.id)
    except Exception:  # broker down must never break a booking
        pass
    return n
