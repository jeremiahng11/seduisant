"""Signing someone out everywhere: every token carries the account's session version; bumping it (disabling the
account, an admin's 'Sign out of all devices', a password reset by admin, leaving, deleting) makes all existing
sign-ins stop at their next request."""
from django.db.models import F
from rest_framework import exceptions
from rest_framework_simplejwt.authentication import JWTAuthentication
from rest_framework_simplejwt.tokens import RefreshToken

CLAIM = "sv"


def issue(user):
    t = RefreshToken.for_user(user)
    t[CLAIM] = user.session_version
    return t


def sign_out_everywhere(user):
    from core.models import User
    User.objects.filter(pk=user.pk).update(session_version=F("session_version") + 1)
    user.refresh_from_db(fields=["session_version"])


class _Gone(exceptions.AuthenticationFailed):
    default_code = "signed_out"


def _check(user, token):
    if not user.is_active:
        raise _Gone({"code": "account_disabled", "detail": "This account has been disabled. Ask your manager or HQ."})
    if int(token.get(CLAIM, 0) or 0) != user.session_version:
        raise _Gone({"code": "signed_out", "detail": "You were signed out. Please sign in again."})


class OffDuty(exceptions.PermissionDenied):
    default_code = "off_duty"


class Auth(JWTAuthentication):
    def authenticate(self, request):
        res = super().authenticate(request)
        if res is not None:
            from core import duty
            if not duty.allowed_path(request.path) and duty.locked(res[0]):
                raise OffDuty({"code": "off_duty", "detail": "Clock in to use this. Client details, bookings and sales "
                                                              "are only available while you're clocked in."})
        return res

    def get_user(self, validated_token):
        from core.models import User
        uid = validated_token.get("user_id")
        user = User.objects.filter(pk=uid).first()
        if user is None:
            raise _Gone({"code": "signed_out", "detail": "You were signed out. Please sign in again."})
        _check(user, validated_token)
        return user


