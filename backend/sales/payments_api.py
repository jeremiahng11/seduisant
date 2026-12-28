"""Stripe webhook and the app's 'I'm back from Stripe' check."""
import logging
import os

from django.views.decorators.csrf import csrf_exempt
from rest_framework import permissions
from rest_framework.decorators import api_view, authentication_classes, permission_classes
from rest_framework.response import Response

from core.errors import BusinessError
from sales import payments as P
from sales.models import OnlinePayment

log = logging.getLogger(__name__)


@csrf_exempt
@api_view(["POST"])
@authentication_classes([])
@permission_classes([permissions.AllowAny])
def stripe_webhook(request):
    import stripe
    secret = os.environ.get("STRIPE_WEBHOOK_SECRET", "")
    if not secret:
        return Response({"detail": "webhook not configured"}, status=503)
    try:
        event = stripe.Webhook.construct_event(request.body, request.META.get("HTTP_STRIPE_SIGNATURE", ""), secret)
    except (ValueError, stripe.error.SignatureVerificationError):
        return Response({"detail": "bad signature"}, status=400)
    try:
        P.handle_event(event)
    except BusinessError as e:          # e.g. Stripe not configured: tell Stripe to retry later
        log.warning("stripe webhook: %s", e.detail)
        return Response({"detail": e.detail}, status=503)
    return Response({"received": True})


@api_view(["POST"])
def stripe_return(request):
    """The client app calls this when Stripe sends her back, so the result shows at once even if the webhook is late."""
    sid = str(request.data.get("session_id") or "")
    op = OnlinePayment.objects.filter(session_id=sid).first()
    if not op or (op.user_id and op.user_id != request.user.pk and not request.user.is_internal):
        raise BusinessError("not_found", "Payment not found", 404)
    if op.status == OnlinePayment.Status.OPEN:
        op = P.apply_session(sid) or op
    return Response({"status": op.status, "kind": op.kind, "object_id": op.object_id, "code": op.code,
                     "amount": op.amount, "method": op.method, "note": op.note})
