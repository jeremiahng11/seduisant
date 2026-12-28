from django.db import transaction

from core.models import Notification


def notify(user, kind, title, body="", **data):
    """Store an in-app notification, then (after the transaction commits) push it to the user's phones."""
    n = Notification.objects.create(user=user, kind=kind, title=title, body=body, data=data)

    def _send():
        try:
            from core.tasks import deliver_notification
            deliver_notification.delay(n.id)
        except Exception:  # broker down must never break a booking
            pass
    transaction.on_commit(_send)
    return n
