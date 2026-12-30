from rest_framework.decorators import api_view, permission_classes
from rest_framework.permissions import AllowAny
from rest_framework.response import Response

from core import audit, push
from core.errors import BusinessError
from core.models import PushSubscription


@api_view(["GET"])
@permission_classes([AllowAny])
def push_key(request):
    return Response({"public_key": push.keys()[0]})


@api_view(["POST"])
def subscribe(request):
    sub = request.data.get("subscription") or {}
    endpoint, k = str(sub.get("endpoint") or ""), sub.get("keys") or {}
    if not endpoint.startswith("https://") or not k.get("p256dh") or not k.get("auth"):
        raise BusinessError("bad_subscription", "This phone couldn't be set up for notifications")
    obj, made = PushSubscription.objects.update_or_create(
        endpoint=endpoint, defaults={"user": request.user, "p256dh": k["p256dh"][:200], "auth": k["auth"][:100],
                                     "device": str(request.data.get("device") or "")[:80], "failures": 0})
    if made:
        audit.log("push.subscribed", actor=request.user, entity="PushSubscription", entity_id=obj.pk, after={"device": obj.device})
    return Response({"ok": True, "devices": request.user.push_subscriptions.count()})


@api_view(["POST"])
def unsubscribe(request):
    n, _ = PushSubscription.objects.filter(user=request.user, endpoint=str(request.data.get("endpoint") or "")).delete()
    return Response({"ok": True, "removed": n})


@api_view(["POST"])
def test_push(request):
    sent = push.send_to_user(request.user, "Notifications are on", "This is how Séduisant will reach you.",
                             url="/me" if request.user.role == "CLIENT" else "/staff", tag="test")
    if not sent:
        raise BusinessError("push_failed", "Couldn't reach this phone. Turn notifications off and on again.")
    return Response({"sent": sent})
