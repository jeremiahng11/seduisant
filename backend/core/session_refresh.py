"""The token refresh endpoint: also refuses disabled accounts and sign-ins ended by an admin."""
from rest_framework_simplejwt.serializers import TokenRefreshSerializer
from rest_framework_simplejwt.tokens import RefreshToken
from rest_framework_simplejwt.views import TokenRefreshView

from core.sessions import _Gone, _check


class _RefreshSer(TokenRefreshSerializer):
    def validate(self, attrs):
        from core.models import User
        t = RefreshToken(attrs["refresh"])
        user = User.objects.filter(pk=t.get("user_id")).first()
        if user is None:
            raise _Gone({"code": "signed_out", "detail": "You were signed out. Please sign in again."})
        _check(user, t)
        return super().validate(attrs)


class Refresh(TokenRefreshView):
    serializer_class = _RefreshSer
